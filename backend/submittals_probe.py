"""Submittals live read-only probe (submittals plan, Task 0): answers the plan's checks 1-20
(with A1-A13, S1-S8, T1-T3, C1-C4, V1-V4, D1-D4, R1-R4) against one project's ACC connection
and writes anonymized fixtures. Entry point: `scripts/probe_submittals.py`.

    poetry run python scripts/probe_submittals.py --project <id> --anonymize \
        [--out tests/fixtures/submittals] [--report backups/probe-submittals.json] \
        [--nya-items ID,ID,...] [--private-item ID] [--responded-item ID] \
        [--tool-off-project PLATFORM_PROJECT_ID] [--max-calls 600]

Read only, by construction:
- every probe call goes through `ProbeTransport._call`, which refuses any method but GET
  (`NotAGet`) before anything is sent, and stops at the call cap (`CallBudgetExceeded`);
- the AccClient underneath gets a `GetOnlySession`, so even a code path outside the probe
  cannot send anything but GET. The one exception is the OAuth token refresh (POST to the APS
  token endpoint, `grant_type=refresh_token`): it reads no ACC data and changes nothing in ACC;
  the refreshed token pair is stored in the LOCAL database, as every client does.
- `signeds3download` is a GET in the APS OSS API; its URL is a credential: only its scheme and
  host suffix are kept (`signed_url_shape`), never the URL, and the file is never downloaded.

The database is the local one only (`PG_HOST` must be a loopback host; anything else: exit 2).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from backend.errors import AccAuthExpired, AccError

UTC = timezone.utc
PACIFIC = ZoneInfo("America/Los_Angeles")

MAX_CALLS = 600
PAGE = 50  # Submittals lists: limit 1-50
ADMIN_PAGE = 200
FILL_SAMPLE = 50  # first N listed items for fill rates / names (checks 10, 13)
MULTI_REV_ITEMS = 10  # check 9
NYA_ITEMS_MAX = 20  # check 5
LIST_PAGE_CAP = 80  # 4,000 items
LOOKUP_PAGE_CAP = 6
ADMIN_PAGE_CAP = 3
FILTER_PAGE_CAP = 4
OPEN_STATE_IDS = ("sbc-1", "mgr-1", "rev", "mgr-2")
SUBMITTALS_BASE = "construction/submittals/v2/projects"
STORAGE_URN_PREFIX = "urn:adsk.objects:os.object:"

ANSWERED, PARTIAL, NEEDS_INPUT = "answered", "partial", "needs input"
HOLDS, WRONG, UNKNOWN = "holds", "wrong", "unknown"
NOT_PROBE = "not a probe check"


class NotAGet(AssertionError):
    """The probe tried a method other than GET (nothing was sent)."""


class CallBudgetExceeded(RuntimeError):
    """The probe reached its call cap; the remaining network checks are skipped."""


def assert_get(method: str) -> None:
    if str(method).upper() != "GET":
        raise NotAGet(f"the submittals probe sends GET only, refused {method}")


# ---------------------------------------------------------------- transport (GET only)

class GetOnlySession:
    """A `requests.Session` stand-in for the probe's AccClient: GET only, plus the OAuth token
    refresh POST (`token_url`, `grant_type=refresh_token`). Anything else raises `NotAGet`
    before a byte is sent."""

    def __init__(self, inner, token_url: str):
        self.inner = inner
        self.token_url = token_url
        self.token_refreshes = 0

    def request(self, method, url, **kwargs):
        m = str(method).upper()
        if m == "POST" and url == self.token_url and \
                (kwargs.get("data") or {}).get("grant_type") == "refresh_token":
            self.token_refreshes += 1
            # never followed: a 307/308 would send the POST on to another URL through the
            # inner session, past this GET-only guard
            return self.inner.request(method, url, **{**kwargs, "allow_redirects": False})
        assert_get(m)
        return self.inner.request(method, url, **kwargs)

    def close(self):
        close = getattr(self.inner, "close", None)
        if close:
            close()


@dataclass
class Answer:
    status: int
    body: dict | None
    text: str = ""
    ms: float = 0.0

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class Paged:
    rows: list
    total: int | None
    pages: int
    status: int
    first_body: dict | None
    exact: bool | None  # rows read == ACC's total (None: no total given)
    page_lengths: list = field(default_factory=list)
    totals_seen: list = field(default_factory=list)
    text: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class ProbeTransport:
    """Every probe call: GET only, counted against `max_calls`, one token of the process's
    Submittals rate bucket each (`take`). `request(method, path, *, params, pause)` is the
    AccClient's `request` (raises AccError on a non-2xx answer)."""

    def __init__(self, request: Callable, platform_id: str, *, max_calls: int = MAX_CALLS,
                 take: Callable[[], object] | None = None, submittals_pause=None,
                 clock: Callable[[], float] = time.monotonic):
        self._request = request
        self.platform_id = platform_id
        self.max_calls = int(max_calls)
        self.take = take or (lambda: None)
        self.pause = submittals_pause
        self.clock = clock
        self.calls = 0
        self.by_api: Counter[str] = Counter()
        self.statuses: Counter[int] = Counter()

    def get(self, path: str, params: dict | None = None, *, api: str = "submittals",
            project: str | None = None) -> Answer:
        """`api="submittals"`: `path` under the project's Submittals base (`project` overrides
        the platform project id, check T1); `api="raw"`: `path` is the whole API path."""
        return self._call("GET", path, params, api=api, project=project)

    def _call(self, method: str, path: str, params: dict | None, *, api: str,
              project: str | None) -> Answer:
        assert_get(method)
        if self.calls >= self.max_calls:
            raise CallBudgetExceeded(f"call cap {self.max_calls} reached")
        self.calls += 1
        self.by_api[api] += 1
        self.take()
        if api == "submittals":
            full = f"{SUBMITTALS_BASE}/{quote(project or self.platform_id, safe='')}/" \
                   f"{path.lstrip('/')}"
            pause = self.pause
        else:
            full, pause = path, None
        t0 = self.clock()
        try:
            body = self._request("GET", full, params=params, pause=pause)
            ans = Answer(200, body if isinstance(body, dict) else {}, "")
        except AccError as e:
            ans = Answer(int(e.status or 0), None, str(e.body or ""))
        ans.ms = round((self.clock() - t0) * 1000.0, 1)
        self.statuses[ans.status] += 1
        return ans

    def paged(self, path: str, params: dict | None = None, *, api: str = "submittals",
              page_size: int = PAGE, page_cap: int = LOOKUP_PAGE_CAP) -> Paged:
        rows: list = []
        lengths: list = []
        totals: list = []
        first = None
        total = None
        offset = 0
        status = 200
        text = ""
        pages = 0
        for _ in range(page_cap):
            a = self.get(path, {**(params or {}), "limit": page_size, "offset": offset}, api=api)
            pages += 1
            if not a.ok:
                status, text = a.status, a.text
                break
            body = a.body or {}
            if first is None:
                first = body
            page = [r for r in body.get("results") or [] if isinstance(r, dict)]
            t = (body.get("pagination") or {}).get("totalResults")
            if t is not None:
                total = int(t)
                totals.append(total)
            rows.extend(page)
            lengths.append(len(page))
            offset += len(page)
            if not page or (total is not None and offset >= total) or \
                    (total is None and len(page) < page_size):
                break
        exact = None if total is None else len(rows) == total
        return Paged(rows, total, pages, status, first, exact, lengths, totals, text)


# ---------------------------------------------------------------- anonymizer

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                     r"[0-9a-fA-F]{12}")
FAKE_UUID_RE = re.compile(r"00000000-0000-0000-0000-\d{12}")  # the only UUIDs fixtures may hold
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]+")
URN_RE = re.compile(r"urn:[^\s\"'<>]+", re.I)
AMZ_RE = re.compile(r"[?&]?X-Amz-[A-Za-z-]+=[^&\s\"']*", re.I)
INC_RE = re.compile(r"\binc(?:rement)?s?\s*\d+(?:\s*(?:-|thru|through|and|&|,)\s*\d+)*", re.I)
FILE_EXT_RE = re.compile(r"\.([A-Za-z0-9]{1,5})$")

# Values kept as they are (ACC enums and words; never ids or names).
ENUM_KEYS = frozenset({"stateId", "statusId", "categoryId", "assignedToType", "managerType",
                       "subcontractorType", "userType", "ballInCourtType", "status",
                       "priority", "isFileUploaded", "isRequired", "isActive", "value"})
ID_KEYS = {"itemId": "item", "stepId": "step", "taskId": "task", "specId": "spec",
           "packageId": "package", "typeId": "type", "responseId": "response",
           "companyId": "company", "roleId": "role", "roleIds": "role", "userId": "user",
           "autodeskId": "user", "projectId": "project", "accountId": "account",
           "memberGroupId": "group", "ballInCourtUsers": "user", "ballInCourt": "user",
           "ballInCourtCompanies": "company", "ballInCourtRoles": "role",
           "attachmentId": "att", "revisionId": "revision", "parentId": "id"}
PARTY_KEYS = {"assignedTo": "assignedToType", "manager": "managerType",
              "subcontractor": "subcontractorType"}
PARTY_TYPE_KIND = {"1": "user", "2": "company", "3": "role"}
NAME_KEYS = frozenset({"name", "displayName", "firstName", "lastName", "fullName",
                       "companyName", "projectName", "accountName", "hubName", "nickname"})
EMAIL_KEYS = frozenset({"email", "emailAddress"})
TEXT_KEYS = frozenset({"description", "responseComment", "comment", "comments", "notes",
                       "note", "body", "question", "answer"})
# Free-text names (item, package and spec titles carry trade-partner / vendor names):
# -> `title-NNNN`, a leading INC tag kept as it is written, other INC tags after it.
TITLE_KEYS = frozenset({"title", "packageTitle", "specTitle", "packageSpecTitle",
                        "packageName", "specName", "itemTitle", "subject"})
CHILD_HINT = {"tasks": "task", "steps": "step", "results": None, "revisions": "revision",
              "attachments": "att", "roles": "role", "companies": "company",
              "users": "user", "statuses": "status", "states": "state",
              "itemStates": "state"}


class Anonymizer:
    """Stable fakes for one probe run: a real value always maps to the same fake, in every
    file and in the report. Ids -> `<kind>-NNNN` (the connected account -> `user-nya-1`, its
    company -> `company-nya`, as the documented-example fixtures name them); UUIDs inside text
    -> `00000000-0000-0000-0000-NNNNNNNNNNNN`; emails -> `email-NNNN`; URLs, `urn:` values and
    `x-amz` query strings stripped; known names (project, companies, people) -> `name-NNNN`;
    free text (descriptions, comments) -> `text-NNNN`, keeping its INC tags; titles (item,
    package, spec) -> `title-NNNN`, keeping a leading INC tag."""

    def __init__(self, *, known: dict[str, str] | None = None,
                 names: list[str] | tuple[str, ...] = ()):
        self.table: dict[str, str] = {}
        self.counters: Counter[str] = Counter()
        for real, fake in (known or {}).items():
            if real:
                self.table[str(real)] = fake
        self.names = sorted({n.strip() for n in names if n and len(n.strip()) >= 4},
                            key=len, reverse=True)
        self._name_res = [re.compile(re.escape(n), re.I) for n in self.names]

    def _new(self, kind: str) -> str:
        self.counters[kind] += 1
        n = self.counters[kind]
        if kind == "uuid":
            return f"00000000-0000-0000-0000-{n:012d}"
        return f"{kind}-{n:04d}"

    def fake(self, value, kind: str | None) -> str:
        real = str(value)
        if real in self.table:
            return self.table[real]
        if kind is None:
            kind = "uuid" if UUID_RE.fullmatch(real) else "id"
        out = self._new(kind)
        self.table[real] = out
        return out

    def _file(self, value: str) -> str:
        if value in self.table:
            return self.table[value]
        m = FILE_EXT_RE.search(value)
        out = self._new("file") + ("." + m.group(1).lower() if m else "")
        self.table[value] = out
        return out

    def _email(self, value: str) -> str:
        key = value.lower()
        if key not in self.table:
            self.table[key] = self._new("email")
        return self.table[key]

    def scrub(self, text: str) -> str:
        """Free text with every URL, urn, x-amz string, email, known id, UUID and known name
        replaced."""
        s = AMZ_RE.sub("", text)
        s = URL_RE.sub("url-stripped", s)
        s = URN_RE.sub("urn-stripped", s)
        s = EMAIL_RE.sub(lambda m: self._email(m.group(0)), s)
        for real in sorted((r for r in self.table if len(r) >= 6), key=len, reverse=True):
            if real in s:
                s = s.replace(real, self.table[real])
        s = UUID_RE.sub(lambda m: m.group(0) if FAKE_UUID_RE.fullmatch(m.group(0))
                        else self.fake(m.group(0), "uuid"), s)
        for rx in self._name_res:
            s = rx.sub(lambda m: self.fake("name:" + m.group(0).casefold(), "name"), s)
        return s

    def _text(self, value: str) -> str:
        tags = sorted({re.sub(r"\s+", " ", m.group(0)).strip() for m in INC_RE.finditer(value)})
        out = self._new("text")
        return f"{out} [{'; '.join(tags)}]" if tags else out

    def _title(self, value: str) -> str:
        lead = INC_RE.match(value.strip())
        fake = self.fake("title:" + value.strip().casefold(), "title")
        rest = value.strip()[lead.end():] if lead else value
        tags = sorted({re.sub(r"\s+", " ", m.group(0)).strip() for m in INC_RE.finditer(rest)})
        out = f"{lead.group(0)} - {fake}" if lead else fake
        return f"{out} [{'; '.join(tags)}]" if tags else out

    def _id_value(self, value, kind: str | None):
        if isinstance(value, list):
            return [self._id_value(v, kind) for v in value]
        if isinstance(value, dict):
            return self.anonymize(value, kind)
        if isinstance(value, str) and value and not (value.isdigit() and len(value) <= 3):
            return self.fake(value, kind)  # short numbers are enum ids (statuses), kept
        return value

    def anonymize(self, obj, hint: str | None = None):
        """A deep copy of `obj` with ids, names, emails, URLs and urns replaced. `hint` is the
        kind of the objects' own `id` (e.g. "item" for an items page)."""
        if isinstance(obj, list):
            return [self.anonymize(v, hint) for v in obj]
        if isinstance(obj, str):
            return self.scrub(obj)
        if not isinstance(obj, dict):
            return obj
        out = {}
        for k, v in obj.items():
            key = self._key(k) if isinstance(k, str) else k
            out[key] = self._value(obj, k, v, hint)
        return out

    def _key(self, k: str) -> str:
        """A dict key: ACC's own field names are kept as they are (a substring replace once
        turned `createdAt` into `id-0011dAt`, `create` being a faked permission id); only a
        key that is itself a known id or a UUID is replaced."""
        if k in self.table:
            return self.table[k]
        if UUID_RE.fullmatch(k) and not FAKE_UUID_RE.fullmatch(k):
            return self.fake(k, "uuid")
        return k

    def _value(self, parent: dict, k, v, hint: str | None):
        if v is None or isinstance(v, bool | int | float):
            return v
        if not isinstance(k, str):
            return self.anonymize(v, hint)
        if "urn" in k.lower() and not isinstance(v, dict | list):
            return "urn-stripped"
        if k in ENUM_KEYS and isinstance(v, str):
            return self.scrub(v)
        if k == "id":
            kind = hint
            if parent.get("userType") is not None:
                kind = PARTY_TYPE_KIND.get(str(parent["userType"]), "party")
            return self._id_value(v, kind)
        if k in ID_KEYS:
            return self._id_value(v, ID_KEYS[k])
        if k in PARTY_KEYS:
            kind = PARTY_TYPE_KIND.get(str(parent.get(PARTY_KEYS[k])), "party")
            return self._id_value(v, kind)
        if k.endswith("By") and isinstance(v, str):
            return self.fake(v, "user")
        if k in EMAIL_KEYS and isinstance(v, str):
            return self._email(v)
        if k in NAME_KEYS and isinstance(v, str):
            if FILE_EXT_RE.search(v) and hint in ("att", None):
                return self._file(v)
            return self.fake("name:" + v.strip().casefold(), "name")
        if k in TEXT_KEYS and isinstance(v, str):
            return self._text(v) if v.strip() else v
        if k in TITLE_KEYS and isinstance(v, str):
            return self._title(v) if v.strip() else v
        if isinstance(v, list):
            child = CHILD_HINT.get(k, "id")
            return self.anonymize(v, hint if child is None else child)
        if isinstance(v, dict):
            child = CHILD_HINT.get(k, "id")
            return self.anonymize(v, hint if child is None else child)
        return self.anonymize(v, hint)


def fixture_leaks(text: str) -> list[str]:
    """What a fixture must never hold: '@', 'urn:', 'http(s)://', x-amz strings, and UUIDs
    other than the stable fakes. Each hit as a short reason (no value)."""
    hits = []
    if "@" in text:
        hits.append("'@'")
    if "urn:" in text.lower():
        hits.append("'urn:'")
    if "https://" in text.lower() or "http://" in text.lower():
        hits.append("a URL")
    if "x-amz" in text.lower():
        hits.append("an x-amz string")
    if any(not FAKE_UUID_RE.fullmatch(m.group(0)) for m in UUID_RE.finditer(text)):
        hits.append("a real UUID")
    return hits


def signed_url_shape(url: str | None) -> dict:
    """The only things kept of a signed download URL: its scheme and host suffix (the last
    two host labels), and whether the adapter would accept its host (assumption A10)."""
    from backend.acc.submittals import SIGNED_URL_HOST_SUFFIXES
    try:
        parts = urlsplit(url or "")
        host = (parts.hostname or "").lower()
        scheme = parts.scheme
    except ValueError:
        host, scheme = "", ""
    suffix = ".".join(host.split(".")[-2:]) if host else ""
    return {"scheme": scheme or None, "hostSuffix": suffix or None,
            "adapterAccepts": scheme == "https" and host.endswith(SIGNED_URL_HOST_SUFFIXES)}


# ---------------------------------------------------------------- pure helpers

def value_type(v) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int | float):
        return "number"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "object"
    s = str(v)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return "date"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T[\d:.]+(Z|[+-]\d{2}:?\d{2})?", s):
        return "datetime"
    return "string"


def filled(v) -> bool:
    return v not in (None, "", [], {})


PARTY_LIST_KEYS = frozenset({"ballInCourtUsers", "ballInCourtCompanies", "ballInCourtRoles",
                             "watchers"})


def key_fill(payloads: list[dict]) -> dict:
    """Check 13: every top-level key (and one level down in nested objects that are not party
    lists) with its fill count and one example value type."""
    top: dict[str, dict] = {}
    nested: dict[str, dict] = {}

    def add(store: dict, key: str, v) -> None:
        e = store.setdefault(key, {"filled": 0, "type": None})
        if filled(v):
            e["filled"] += 1
            if e["type"] is None:
                e["type"] = value_type(v)

    for p in payloads:
        for k, v in p.items():
            add(top, k, v)
            if isinstance(v, dict) and k not in PARTY_LIST_KEYS:
                for k2, v2 in v.items():
                    add(nested, f"{k}.{k2}", v2)
    for e in list(top.values()) + list(nested.values()):
        e["type"] = e["type"] or "empty"
    return {"sampleSize": len(payloads), "keys": dict(sorted(top.items())),
            "nested": dict(sorted(nested.items()))}


def _dt(value) -> datetime | None:
    if not filled(value):
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        out = datetime.fromisoformat(text)
        return out if out.tzinfo else out.replace(tzinfo=UTC)
    except ValueError:
        return None


def updated_filter_verdict(items: list[dict], start: date, end: date, filtered_total: int | None,
                           unfiltered_total: int | None) -> dict:
    """Check 1 / S5: does the `updatedAt` filter match by UTC or by Pacific date? Compares
    ACC's filtered total with the listed items whose `updatedAt` falls in [start, end]."""
    utc = pac = 0
    for it in items:
        t = _dt(it.get("updatedAt"))
        if t is None:
            continue
        utc += start <= t.astimezone(UTC).date() <= end
        pac += start <= t.astimezone(PACIFIC).date() <= end
    if filtered_total is None:
        match = "no total"
    elif filtered_total == unfiltered_total and utc != unfiltered_total:
        match = "ignored"
    elif filtered_total == utc and utc != pac:
        match = "UTC"
    elif filtered_total == pac and utc != pac:
        match = "Pacific"
    elif filtered_total == utc == pac:
        match = "UTC or Pacific (no item near midnight)"
    else:
        match = "unclear"
    return {"filteredTotal": filtered_total, "unfilteredTotal": unfiltered_total,
            "expectedUtc": utc, "expectedPacific": pac, "match": match}


def check(state: str, summary: str, /, **answer) -> dict:
    """One check's entry: its state (answered / partial / needs input / skipped / error), a
    one-line summary, and the details."""
    return {"status": state, "summary": summary, "answer": answer}


def verdict(v: str, evidence: str) -> dict:
    return {"verdict": v, "evidence": evidence}


def _yes(b) -> str:
    return "yes" if b else "no"


def _state_counts(rows) -> dict:
    return dict(Counter(str(r.get("stateId")) for r in rows))


# ---------------------------------------------------------------- the probe

@dataclass
class ProbeContext:
    """What the probe knows from the local database (no ACC call)."""
    project_id: str
    platform_id: str
    hub_id: str = ""
    region: str = ""
    stored_user_id: str | None = None
    people: dict[str, str] = field(default_factory=dict)  # store.get_people
    user_companies: dict[str, str] = field(default_factory=dict)  # store.get_companies
    names: tuple[str, ...] = ()  # project / company / people names to strip


@dataclass
class ProbeOptions:
    nya_items: tuple[str, ...] = ()
    private_item: str | None = None
    responded_item: str | None = None
    tool_off_project: str | None = None


FIXTURE_HINTS = {"items_page.json": "item", "item.json": "item", "revisions.json": "revision",
                 "steps.json": "step", "steps_rev0.json": "step", "tasks.json": "task",
                 "attachments.json": "att", "responses.json": "response",
                 "metadata.json": "meta", "users_me.json": "user",
                 "error_bad_filter.json": "id", "error_private.json": "id",
                 "item_keys.json": "id"}


class Probe:
    """Runs the checks over a `ProbeTransport`; `report` and `fixtures` (raw payloads, file
    name -> JSON) are its output. A check that runs out of calls or fails is recorded as such;
    the others still run (only AccAuthExpired stops the probe)."""

    def __init__(self, transport: ProbeTransport, ctx: ProbeContext,
                 opts: ProbeOptions | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 clock: Callable[[], float] = time.monotonic):
        self.t = transport
        self.ctx = ctx
        self.opts = opts or ProbeOptions()
        self.now = now
        self.clock = clock
        self.checks: dict[str, dict] = {}
        self.assumptions: dict[str, dict] = {}
        self.fixtures: dict[str, object] = {}
        self.stops: list[str] = []
        self.notes: list[str] = []
        self.names_seen: set[str] = set()  # names read from ACC (anonymizer input)
        # gathered state
        self.me: Answer | None = None
        self.me_id: str | None = None
        self.meta: Answer | None = None
        self.lookups: dict[str, Paged] = {}
        self.listing: Paged | None = None
        self.items: list[dict] = []
        self.steps: dict[str, Paged] = {}
        self.multi: dict[str, dict] = {}
        self.attachments: dict[str, Paged] = {}
        self.timing_ms: dict[str, float] = {}
        self.tasks_fetched: set[str] = set()  # step ids whose tasks came from the tasks call
        self.got: dict[str, object] = {}  # everything else gathered, by topic
        self.budget_hit = False

    # ------------------------------------------------------------ driver

    def run(self) -> dict:
        steps = [("basics", self._basics), ("list", self._list_all),
                 ("filters", self._filters), ("item reads", self._item_reads),
                 ("revisions", self._details_multi), ("attachments", self._attachments),
                 ("nya items", self._nya_items), ("tool off", self._tool_off),
                 ("first items' steps", self._details_sample)]
        for name, fn in steps:
            if self.budget_hit:
                self.notes.append(f"{name}: skipped (call cap reached)")
                continue
            try:
                fn()
            except CallBudgetExceeded:
                self.budget_hit = True
                self.notes.append(f"{name}: stopped at the call cap ({self.t.max_calls})")
            except AccAuthExpired:
                raise
            except Exception as e:  # noqa: BLE001 - a probe step failing is a finding
                self.notes.append(f"{name}: failed ({type(e).__name__}: {str(e)[:200]})")
        self._answer_all()
        return self.report()

    def report(self) -> dict:
        return {
            "probe": "submittals", "takenAt": self.now().isoformat(),
            "project": self.ctx.project_id,
            "calls": {"total": self.t.calls, "cap": self.t.max_calls,
                      "byApi": dict(self.t.by_api),
                      "statuses": {str(k): v for k, v in sorted(self.t.statuses.items())}},
            "checks": dict(sorted(self.checks.items(), key=lambda kv: int(kv[0]))),
            "assumptions": self.assumptions, "stops": self.stops, "notes": self.notes,
        }

    # ------------------------------------------------------------ gathering

    def _admin_path(self, suffix: str) -> str:
        return f"construction/admin/v1/projects/{quote(self.ctx.platform_id, safe='')}/{suffix}"

    def _basics(self) -> None:
        t0 = self.clock()
        self.me = self.t.get("users/me")
        if self.me.ok:
            self._fix("users_me.json", self.me.body)
            body = self.me.body or {}
            self.me_id = str(body.get("id") or (body.get("user") or {}).get("id") or "") or None
        if self.me_id:
            self.got["user"] = self.t.get(self._admin_path(f"users/{quote(self.me_id, safe='')}"),
                                            api="raw")
        self.timing_ms["account"] = round((self.clock() - t0) * 1000.0, 1)
        self.meta = self.t.get("metadata")
        if self.meta.ok:
            self._fix("metadata.json", self.meta.body)
        for name in ("responses", "item-types", "specs", "packages"):
            self.lookups[name] = self.t.paged(name, page_cap=LOOKUP_PAGE_CAP)
        self._fix("responses.json", self.lookups["responses"].first_body)
        self.got["companies"] = self.t.paged(self._admin_path("companies"), api="raw",
                                               page_size=ADMIN_PAGE, page_cap=ADMIN_PAGE_CAP)
        self.got["users"] = self.t.paged(self._admin_path("users"), api="raw",
                                           page_size=ADMIN_PAGE, page_cap=ADMIN_PAGE_CAP)
        account = self.ctx.hub_id[2:] if self.ctx.hub_id.startswith("b.") else self.ctx.hub_id
        if account:
            self.got["roles"] = self.t.get(
                f"hq/v1/accounts/{quote(account, safe='')}/projects/"
                f"{quote(self.ctx.platform_id, safe='')}/industry_roles", api="raw")
        for r in self.got["companies"].rows:
            if filled(r.get("name")):
                self.names_seen.add(str(r["name"]))
        for r in self.got["users"].rows:
            for k in ("name", "firstName", "lastName", "companyName"):
                if filled(r.get(k)):
                    self.names_seen.add(str(r[k]))

    def _list_all(self) -> None:
        self.listing = self.t.paged("items", page_cap=LIST_PAGE_CAP)
        self.items = self.listing.rows
        self._fix("items_page.json", self.listing.first_body)

    def _filter_page(self, flt: dict) -> Answer:
        return self.t.get("items", {**flt, "limit": PAGE, "offset": 0})

    def _filters(self) -> None:
        unfiltered = self.listing.total if self.listing else None
        today = self.now().astimezone(UTC).date()
        out = {}
        for days in (1, 7):
            start = today - timedelta(days=days)
            rng = f"{start.isoformat()}..{today.isoformat()}"
            p = self.t.paged("items", {"filter[updatedAt]": rng}, page_cap=FILTER_PAGE_CAP)
            rows_in = sum(1 for r in p.rows if (d := _dt(r.get("updatedAt"))) is not None
                          and start <= d.astimezone(UTC).date() <= today)
            v = updated_filter_verdict(self.items, start, today, p.total if p.ok else None,
                                       unfiltered)
            out[f"{days}d"] = {"range": rng, "status": p.status, "rowsRead": len(p.rows),
                               "rowsInUtcRange": rows_in, **v,
                               "error": p.text[:300] if not p.ok else None}
            if p.ok and (p.total or 0) > 0:
                break
        self.got["updated_filter"] = out
        states = {}
        for label, flt in (("stateId=void", {"filter[stateId]": "void"}),
                           ("statusId=4", {"filter[statusId]": "4"}),
                           ("stateId=bogus", {"filter[stateId]": "bogus"}),
                           ("stateId=open,list", {"filter[stateId]": ",".join(OPEN_STATE_IDS)})):
            a = self._filter_page(flt)
            states[label] = self._filter_answer(a)
            if label == "stateId=bogus" and not a.ok:
                self.fixtures["error_bad_filter.json"] = _error_body(a)
        if not states["stateId=open,list"]["status"] == 200 or \
                set(states["stateId=open,list"]["stateIds"]) - set(OPEN_STATE_IDS):
            a = self._filter_page({"filter[stateId]": list(OPEN_STATE_IDS)})
            states["stateId=open (repeated key)"] = self._filter_answer(a)
        self.got["state_filters"] = states

    @staticmethod
    def _filter_answer(a: Answer) -> dict:
        rows = [r for r in ((a.body or {}).get("results") or []) if isinstance(r, dict)]
        return {"status": a.status,
                "total": ((a.body or {}).get("pagination") or {}).get("totalResults"),
                "stateIds": _state_counts(rows), "error": a.text[:300] if not a.ok else None}

    def _item_reads(self) -> None:
        if self.items:
            first = self.items[0]
            a = self.t.get(f"items/{quote(str(first.get('id')), safe='')}")
            self.got["item_by_id"] = a
            if a.ok:
                self._fix("item.json", a.body)
        self.got["missing_item"] = self.t.get(
            "items/00000000-0000-0000-0000-000000000000")
        if self.opts.private_item:
            a = self.t.get(f"items/{quote(self.opts.private_item, safe='')}")
            self.got["private_item"] = a
            self.fixtures["error_private.json"] = _error_body(a) if not a.ok else \
                {"note": "the item was readable", "status": a.status}

    def _fix(self, name: str, body) -> None:
        """Keep a fixture as ACC sent it (a copy: the analysis below adds fetched tasks to the
        step rows it reads)."""
        if body is not None:
            self.fixtures[name] = copy.deepcopy(body)

    def _steps_of(self, item_id: str) -> Paged:
        if item_id not in self.steps:
            self.steps[item_id] = self.t.paged(f"items/{quote(item_id, safe='')}/steps")
        return self.steps[item_id]

    def _fill_tasks(self, item_id: str, steps: list[dict], exact: list | None = None) -> int:
        """Steps without inline `tasks` get them from the per-step tasks call (A6); the step
        ids so filled are remembered (`tasks_fetched`). Returns the calls made."""
        calls = 0
        for s in steps:
            if "tasks" in s or not s.get("id"):
                continue
            p = self.t.paged(f"items/{quote(item_id, safe='')}/steps/"
                             f"{quote(str(s['id']), safe='')}/tasks")
            calls += p.pages
            if exact is not None:
                exact.append(p.exact)
            if "tasks.json" not in self.fixtures:
                self._fix("tasks.json", p.first_body)
            s["tasks"] = p.rows
            self.tasks_fetched.add(str(s["id"]))
        return calls

    def _details_multi(self) -> None:
        """Check 9: the first MULTI_REV_ITEMS items with 2+ revisions (first listed first)."""
        sample = {str(it.get("id")) for it in self.items[:FILL_SAMPLE]}
        multi = [it for it in self.items if (_int(it.get("revision")) or 0) >= 1]
        multi.sort(key=lambda it: 0 if str(it.get("id")) in sample else 1)
        for n, it in enumerate(multi[:MULTI_REV_ITEMS]):
            self.multi[str(it["id"])] = self._full_detail(it, fixtures=n == 0)

    def _details_sample(self) -> None:
        """Checks 10 / 12 / A6 / V1: the steps (and tasks) of the first FILL_SAMPLE items."""
        for it in self.items[:FILL_SAMPLE]:
            iid = str(it.get("id"))
            self._fill_tasks(iid, self._steps_of(iid).rows)

    def _full_detail(self, it: dict, *, fixtures: bool) -> dict:
        """Every revision of one item, as the adapter reads it, with the calls counted: the
        current revision (revisions + steps + tasks + attachments) and each past one."""
        iid = str(it["id"])
        seg = quote(iid, safe="")
        exact: list = []
        revs = self.t.paged(f"items/{seg}/revisions")
        cur_steps = self._steps_of(iid)
        current = _int(it.get("revision")) or 0
        numbers = sorted({n for r in revs.rows if (n := _int(r.get("revision"))) is not None})
        exact += [revs.exact, cur_steps.exact]
        if fixtures:
            self._fix("revisions.json", revs.first_body)
            self._fix("steps.json", cur_steps.first_body)
            if cur_steps.rows and cur_steps.rows[0].get("id"):
                # the per-step tasks endpoint, read once whether or not tasks come inline
                sid = quote(str(cur_steps.rows[0]["id"]), safe="")
                p = self.t.paged(f"items/{seg}/steps/{sid}/tasks")
                self.got["tasks_endpoint"] = {"status": p.status, "rows": len(p.rows),
                                              "error": p.text[:300] or None}
                self._fix("tasks.json", p.first_body)
        fill = self._fill_tasks(iid, cur_steps.rows, exact)
        att = self.t.paged(f"items/{seg}/attachments")
        self.attachments[iid] = att
        exact.append(att.exact)
        if fixtures:
            self._fix("attachments.json", att.first_body)
        # what the adapter spends (the fixture-only tasks read and the alt param are not)
        current_calls = revs.pages + cur_steps.pages + fill + att.pages
        cur_ids = {s.get("id") for s in cur_steps.rows}
        past: dict[int, dict] = {}
        past_calls = 0
        for r in revs.rows:
            n = _int(r.get("revision"))
            if n is None or n == current:
                continue
            if isinstance(r.get("steps"), list):
                rows = [s for s in r["steps"] if isinstance(s, dict)]
                past[n] = {"source": "revisions payload (inline steps)", "steps": rows,
                           "sameAsCurrent": bool(rows) and {s.get("id") for s in rows} == cur_ids}
            else:
                p = self.t.paged(f"items/{seg}/steps", {"filter[revision]": n})
                past_calls += p.pages
                exact.append(p.exact)
                same = p.ok and bool(p.rows) and {s.get("id") for s in p.rows} == cur_ids
                past[n] = {"source": "steps?filter[revision]", "status": p.status,
                           "steps": p.rows, "sameAsCurrent": same,
                           "revisionKey": sorted({str(s.get("revision")) for s in p.rows
                                                  if "revision" in s})}
                if fixtures and "steps_rev0.json" not in self.fixtures:
                    self._fix("steps_rev0.json", p.first_body)
                if fixtures and (same or not p.ok):
                    alt = self.t.paged(f"items/{seg}/steps", {"revision": n})
                    past[n]["altRevisionParam"] = {
                        "status": alt.status, "rows": len(alt.rows),
                        "sameAsCurrent": alt.ok and {s.get("id") for s in alt.rows} == cur_ids}
            past_calls += self._fill_tasks(iid, past[n]["steps"], exact)
        return {"revisions": revs, "numbers": numbers, "current": current, "past": past,
                "callsCurrentOnly": current_calls, "calls": current_calls + past_calls,
                "exact": exact}

    def _attachments(self) -> None:
        cand = None
        for iid, p in self.attachments.items():
            for a in p.rows:
                if str(a.get("isFileUploaded")).lower() == "true" and \
                        str(a.get("uploadUrn") or "").startswith(STORAGE_URN_PREFIX):
                    cand = (iid, a)
                    break
            if cand:
                break
        if cand is None:
            self.got["signed"] = None
        else:
            bucket, key = str(cand[1]["uploadUrn"])[len(STORAGE_URN_PREFIX):].split("/", 1)
            a = self.t.get(f"oss/v2/buckets/{quote(bucket, safe='')}/objects/"
                           f"{quote(key, safe='')}/signeds3download",
                           {"minutesExpiration": 1}, api="raw")
            shape = signed_url_shape((a.body or {}).get("url")) if a.ok else None
            a.body = None  # the URL is a credential: dropped here, never stored or printed
            self.got["signed"] = {"status": a.status, "shape": shape,
                                    "error": a.text[:300] if not a.ok else None}
        busiest = max(self.attachments.items(), key=lambda kv: len(kv[1].rows), default=None)
        if busiest and busiest[1].rows:
            again = self.t.paged(f"items/{quote(busiest[0], safe='')}/attachments")
            self.got["relist"] = (busiest[1], again)

    def _nya_items(self) -> None:
        ids = list(self.opts.nya_items[:NYA_ITEMS_MAX])
        listed = {str(it.get("id")): it for it in self.items}
        found = {}
        for iid in ids:
            payload = listed.get(iid)
            if payload is None:
                a = self.t.get(f"items/{quote(iid, safe='')}")
                payload = a.body if a.ok else None
            steps = self._steps_of(iid)
            self._fill_tasks(iid, steps.rows)
            found[iid] = {"payload": payload, "steps": steps.rows}
        self.got["nya_items"] = found
        if self.opts.responded_item:
            iid = self.opts.responded_item
            payload = listed.get(iid)
            if payload is None:
                a = self.t.get(f"items/{quote(iid, safe='')}")
                payload = a.body if a.ok else None
            steps = self._steps_of(iid)
            self._fill_tasks(iid, steps.rows)
            self.got["responded_item"] = {"payload": payload, "steps": steps.rows}

    def _tool_off(self) -> None:
        if self.opts.tool_off_project:
            a = self.t.get("items", {"limit": 1, "offset": 0},
                           project=self.opts.tool_off_project)
            self.got["tool_off"] = {"status": a.status, "error": a.text[:300]}

    # ------------------------------------------------------------ answers

    def _answer_all(self) -> None:
        for fn in (self._a_1, self._a_2, self._a_3, self._a_4, self._a_5_8, self._a_6,
                   self._a_7, self._a_9, self._a_10, self._a_11, self._a_12, self._a_13,
                   self._a_14, self._a_15, self._a_16, self._a_17, self._a_18, self._a_19,
                   self._a_20):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - one unanswerable check never hides the rest
                self.notes.append(f"{fn.__name__}: {type(e).__name__}: {str(e)[:200]}")
        for n in range(1, 21):
            self.checks.setdefault(str(n), check("skipped", "no data (an earlier step "
                                                 "failed or the call cap was reached)"))

    def _set(self, n: int, entry: dict) -> None:
        self.checks[str(n)] = entry

    def _a_1(self) -> None:
        f = self.got.get("updated_filter")
        if not f:
            return
        last = list(f.values())[-1]
        honoured = last["status"] == 200 and last["match"] not in ("ignored", "no total")
        tz = Counter("Z" if str(it.get("updatedAt", "")).endswith("Z") else
                     ("offset" if _dt(it.get("updatedAt")) else "none") for it in self.items)
        self._set(1, check(ANSWERED, f"updatedAt filter honoured: {_yes(honoured)}; match "
                           f"{last['match']} (filtered {last['filteredTotal']} vs unfiltered "
                           f"{last['unfilteredTotal']})", windows=f, updatedAtFormat=dict(tz)))

    def _a_2(self) -> None:
        s = self.got.get("state_filters")
        if not s:
            return
        void = s["stateId=void"]
        void_lists = void["status"] == 200 and (void["total"] or 0) > 0 and \
            set(void["stateIds"]) <= {"void"}
        status4 = s["statusId=4"]
        bogus = s["stateId=bogus"]
        self._set(2, check(
            ANSWERED, f"stateId=void lists void items: {_yes(void_lists)}; statusId=4 -> "
            f"{status4['status']} {status4['stateIds']}; stateId=bogus -> {bogus['status']}"
            f"{' (ignored)' if bogus['status'] == 200 else ''}", filters=s))

    def _a_3(self) -> None:
        if self.meta is None:
            return
        body = self.meta.body or {}
        lists = {k: len(v) for k, v in body.items() if isinstance(v, list)}
        has_states = any(k in body for k in ("states", "itemStates"))
        self._set(3, check(ANSWERED if self.meta.ok else "error",
                           f"metadata {self.meta.status}; lists {lists}; state words listed: "
                           f"{_yes(has_states)}", status=self.meta.status, keys=sorted(body),
                           lists=lists, error=self.meta.text[:300] or None))

    def _a_4(self) -> None:
        sig = self.got.get("signed", "missing")
        if sig == "missing":
            return
        if sig is None:
            self._set(4, check("skipped", "no uploaded attachment with an upload urn among "
                               "the items read"))
            return
        ok = sig["status"] == 200
        if not ok:
            self.stops.append("check 4: signeds3download refused (Task 10 ships the 409 path)")
        self._set(4, check(ANSWERED, f"signeds3download (GET) -> {sig['status']}"
                           + (f", {sig['shape']}" if sig["shape"] else ""), **sig))

    def _nya_hits(self, payload: dict | None, steps: list[dict]) -> dict:
        uid = self.me_id
        hits = Counter()
        near = Counter()
        if not payload or not uid:
            return {"hits": {}, "near": {}}
        if uid in [str(x) for x in payload.get("ballInCourtUsers") or []]:
            hits["ballInCourtUsers"] += 1
            for k, kind in (("ballInCourtCompanies", "company"), ("ballInCourtRoles", "role")):
                for x in payload.get(k) or []:
                    near[f"{kind}:{x}"] += 1
        for k in ("manager", "subcontractor"):
            if str(payload.get(k)) == uid:
                hits[k] += 1
        for w in payload.get("watchers") or []:
            if isinstance(w, dict) and str(w.get("id")) == uid:
                hits["watchers"] += 1
        for k, v in payload.items():
            if k.endswith("By") and str(v) == uid:
                hits[k] += 1
        for s in steps:
            tasks = [t for t in s.get("tasks") or [] if isinstance(t, dict)]
            mine = [t for t in tasks if str(t.get("assignedTo")) == uid]
            if mine:
                hits[f"tasks.assignedTo (type {mine[0].get('assignedToType')})"] += 1
                for t in tasks:
                    if t not in mine and str(t.get("assignedToType")) in ("2", "3"):
                        near[f"{PARTY_TYPE_KIND[str(t['assignedToType'])]}:"
                             f"{t.get('assignedTo')}"] += 1
            for t in tasks:
                for k, v in t.items():
                    if k.endswith("By") and str(v) == uid:
                        hits[f"tasks.{k} (assigned type {t.get('assignedToType')})"] += 1
        return {"hits": dict(hits), "near": dict(near)}

    def _a_5_8(self) -> None:
        nya = self.got.get("nya_items") or {}
        uid = self.me_id
        auto = {"ballInCourtUsersAllItems": sum(
            1 for it in self.items if uid and uid in [str(x) for x in
                                                      it.get("ballInCourtUsers") or []]),
                "tasksAssignedToNyaUser": sum(
            1 for p in self.steps.values() for s in p.rows for t in s.get("tasks") or []
            if isinstance(t, dict) and uid and str(t.get("assignedTo")) == uid)}
        if nya:
            per = {iid: self._nya_hits(v["payload"], v["steps"]) for iid, v in nya.items()}
            fields = Counter(k for v in per.values() for k in v["hits"])
            near = Counter(k for v in per.values() for k in v["near"])
            none = [iid for iid, v in per.items() if not v["hits"]]
            if len(none) == len(per):
                self.stops.append("check 5: NYA's user appears in no party field of the given "
                                  "items (Q3 before Task 6)")
            self._set(5, check(ANSWERED, f"{len(per)} items: NYA user in {dict(fields)}; "
                               f"{len(none)} items without the user", perItem=per,
                               fieldCounts=dict(fields), companyRoleNear=dict(near.most_common(10)),
                               automatic=auto))
        else:
            self._set(5, check(NEEDS_INPUT, "pass --nya-items with ~20 open item ids that show "
                               f"NYA in the ACC UI; automatic: {auto}", automatic=auto))
        # check 8
        me = self.me.body if self.me and self.me.ok else {}
        adm_user = self.got.get("user")
        comps = self.got.get("companies")
        roles = self.got.get("roles")
        users = self.got.get("users")
        st = {"adminUser": getattr(adm_user, "status", None),
              "adminCompanies": getattr(comps, "status", None),
              "adminRoles": _roles_status(roles), "adminUsersList": getattr(users, "status", None)}
        ub = (adm_user.body or {}) if adm_user is not None and adm_user.ok else {}
        sub_me = {"keys": sorted(me or {}), "companyId": filled((me or {}).get("companyId")),
                  "roleIds": filled((me or {}).get("roleIds")), "roles": (me or {}).get("roles"),
                  "idEqualsStoredIdentity": (self.me_id == self.ctx.stored_user_id)
                  if self.ctx.stored_user_id else None}
        admin_has = {"companyId": filled(ub.get("companyId")),
                     "roleIds": filled(ub.get("roleIds")), "roles": filled(ub.get("roles"))}
        no_ids = not (sub_me["companyId"] or sub_me["roleIds"])
        refused = st["adminUser"] == 403 and st["adminCompanies"] == 403
        self.got["admin_refused_no_ids"] = refused and no_ids  # the stop is decided in A13
        self._set(8, check(ANSWERED if self.me else "error",
                           f"admin users/{{me}} {st['adminUser']}, companies "
                           f"{st['adminCompanies']}, roles {st['adminRoles']}; Submittals "
                           f"users/me companyId {_yes(sub_me['companyId'])}, roleIds "
                           f"{_yes(sub_me['roleIds'])}, id == stored identity "
                           f"{sub_me['idEqualsStoredIdentity']}", statuses=st,
                           submittalsUsersMe=sub_me, adminUserCarries=admin_has,
                           nearNyaOnItems=(self.checks.get("5", {}).get("answer") or {})
                           .get("companyRoleNear")))

    def _a_6(self) -> None:
        p = self.listing
        if p is None:
            return
        ids = [str(r.get("id")) for r in p.rows]
        dupes = len(ids) - len(set(ids))
        ok = p.ok and p.exact is True and dupes == 0
        self._set(6, check(ANSWERED, f"limit=50 paging: {len(p.rows)} rows over {p.pages} "
                           f"pages vs totalResults {p.total}; duplicates {dupes}; exact "
                           f"{_yes(ok)}", rows=len(p.rows), total=p.total, pages=p.pages,
                           duplicates=dupes, totalsStable=len(set(p.totals_seen)) <= 1,
                           status=p.status, error=p.text[:300] or None,
                           capped=p.pages >= LIST_PAGE_CAP and not p.exact))

    def _a_7(self) -> None:
        if self.listing is None:
            return
        self._set(7, check(ANSWERED, "every call was sent without x-ads-region; items list "
                           f"answered {self.listing.status} (project region "
                           f"{self.ctx.region or 'unknown'})",
                           neededHeader=not self.listing.ok, region=self.ctx.region or None))

    def _a_9(self) -> None:
        if not self.multi:
            if self.items:
                self._set(9, check(PARTIAL, "no item with 2+ revisions was read"))
            return
        per = {}
        for iid, d in self.multi.items():
            per[iid] = {"revisions": d["numbers"], "current": d["current"],
                        "past": {str(n): {k: v for k, v in e.items() if k != "steps"}
                                 for n, e in d["past"].items()},
                        "callsAllRevisions": d["calls"],
                        "callsCurrentOnly": d["callsCurrentOnly"]}
        past_entries = [e for d in self.multi.values() for e in d["past"].values()]
        readable = [e for e in past_entries if e.get("status", 200) == 200 and e["steps"]
                    and not e["sameAsCurrent"]]
        steps_all = [s for p in self.steps.values() for s in p.rows] + \
            [s for e in past_entries for s in e["steps"]]
        inline = sum(1 for s in steps_all if str(s.get("id")) not in self.tasks_fetched)
        tasks = [t for s in steps_all for t in s.get("tasks") or [] if isinstance(t, dict)]
        a = self._rules_a_d(steps_all)
        if past_entries and not readable:
            self.stops.append("check 9: past revisions' steps/tasks unreadable (the 'took part' "
                              "definition changes to current revision only, with the user's OK)")
        calls = [d["calls"] for d in self.multi.values()]
        self._set(9, check(ANSWERED, f"past revisions readable: {len(readable)}/"
                           f"{len(past_entries)}; steps with tasks inline: {inline}/"
                           f"{len(steps_all)}; calls per multi-revision item "
                           f"avg {sum(calls) / len(calls):.1f}", perItem=per,
                           tasksSeen=len(tasks), rules=a,
                           tasksEndpoint=self.got.get("tasks_endpoint")))

    @staticmethod
    def _rules_a_d(steps: list[dict]) -> dict:
        """submittal_rules assumptions (a)-(c) of check 9 over the steps read."""
        a_ok = a_bad = c_ok = c_bad = b_done_times = b_done = 0
        statuses = Counter()
        for s in steps:
            st = str(s.get("status") or "")
            if st == "in-progress":
                a_ok += filled(s.get("startedAt"))
                a_bad += not filled(s.get("startedAt"))
            elif st == "completed":
                ok = filled(s.get("completedAt"))
                a_ok += ok
                a_bad += not ok
            for t in s.get("tasks") or []:
                if not isinstance(t, dict):
                    continue
                statuses[str(t.get("status"))] += 1
                if str(t.get("status")) == "completed":
                    b_done += 1
                    b_done_times += filled(t.get("respondedAt")) or filled(t.get("completedAt"))
                if st == "not-started":
                    fine = str(t.get("status")) == "not-started" and not filled(t.get("startedAt"))
                    c_ok += fine
                    c_bad += not fine
        return {"a_stepTimes": {"hold": a_ok, "miss": a_bad},
                "b_taskStatuses": dict(statuses),
                "b_completedWithTime": {"hold": b_done_times, "of": b_done},
                "c_futureStepTasks": {"hold": c_ok, "miss": c_bad}}

    def _party_ids(self) -> tuple[dict, dict]:
        """Check 10: (distinct ids per kind over the first 50 items + their tasks, ball-in-court
        parties per kind)."""
        ids = {"user": set(), "company": set(), "role": set()}
        ball = Counter()
        for it in self.items[:FILL_SAMPLE]:
            for k, kind in (("ballInCourtUsers", "user"), ("ballInCourtCompanies", "company"),
                            ("ballInCourtRoles", "role")):
                for x in it.get(k) or []:
                    sid = str(x.get("id") if isinstance(x, dict) else x)
                    ids[kind].add(sid)
                    ball[kind] += 1
            for k in ("manager", "subcontractor"):
                kind = PARTY_TYPE_KIND.get(str(it.get(f"{k}Type")))
                if kind and filled(it.get(k)):
                    ids[kind].add(str(it[k]))
            p = self.steps.get(str(it.get("id")))
            for s in (p.rows if p else []):
                for t in s.get("tasks") or []:
                    kind = PARTY_TYPE_KIND.get(str(t.get("assignedToType")))
                    if kind and filled(t.get("assignedTo")):
                        ids[kind].add(str(t["assignedTo"]))
        return ids, dict(ball)

    def _payload_names(self) -> tuple[dict, list[str]]:
        """Names the Submittals payloads carry next to an id, and every name-like key seen."""
        names: dict[str, str] = {}
        keys: set[str] = set()

        def walk(o, parent_key=""):
            if isinstance(o, dict):
                for k in o:
                    if "name" in k.lower() and not (k == "name" and parent_key == "att"):
                        keys.add(k)
                if o.get("id") is not None:
                    for k in ("name", "displayName", "companyName", "userName"):
                        if filled(o.get(k)):
                            names[str(o["id"])] = str(o[k])
                for k, v in o.items():
                    walk(v, k)
            elif isinstance(o, list):
                for v in o:
                    walk(v, parent_key)
        walk(self.items[:FILL_SAMPLE])
        walk([s for p in self.steps.values() for s in p.rows])
        walk([a for p in self.attachments.values() for a in p.rows], "att")
        return names, sorted(keys)

    def _admin_names(self) -> dict[str, dict[str, str]]:
        out = {"user": {}, "company": {}, "role": {}}
        comps = self.got.get("companies")
        for c in (comps.rows if isinstance(comps, Paged) else []):
            if filled(c.get("id")) and filled(c.get("name")):
                out["company"][str(c["id"])] = str(c["name"])
        users = self.got.get("users")
        rows = list(users.rows) if isinstance(users, Paged) else []
        u = self.got.get("user")
        if isinstance(u, Answer) and u.ok and u.body:
            rows.append(u.body)
        for r in rows:
            for k in ("autodeskId", "id"):
                if filled(r.get(k)) and filled(r.get("name")):
                    out["user"][str(r[k])] = str(r["name"])
            if filled(r.get("companyId")) and filled(r.get("companyName")):
                out["company"].setdefault(str(r["companyId"]), str(r["companyName"]))
            for role in r.get("roles") or []:
                if isinstance(role, dict) and filled(role.get("id")) and filled(role.get("name")):
                    out["role"][str(role["id"])] = str(role["name"])
        return out

    def _a_10(self) -> None:
        if not self.items:
            return
        from backend.acc.submittals import record_from_acc
        from backend.sources.submittals import parties_json
        from backend.sync_submittals import build_party_names
        ids, ball = self._party_ids()
        payload, name_keys = self._payload_names()
        admin = self._admin_names()
        by_item = {str(it.get("id")): parties_json(record_from_acc(it), ())
                   for it in self.items[:FILL_SAMPLE]}
        learned, _, warnings = build_party_names(by_item, self.ctx.user_companies, {}, {})
        learned_ids = {k for k, v in learned.items() if v.get("source") == "learned"}
        out = {}
        for kind in ("user", "company", "role"):
            s = ids[kind]
            a = {i for i in s if i in payload}
            b = {i for i in s if i in admin[kind]}
            c = {i for i in s if i in self.ctx.people} if kind == "user" else set()
            d = (s & learned_ids) if kind == "company" else set()
            out[kind] = {"ids": len(s), "payload": len(a), "admin": len(b), "people": len(c),
                         "learned": len(d), "named": len(a | b | c | d)}
        ball_companies = {str(x) for it in self.items[:FILL_SAMPLE]
                          for x in it.get("ballInCourtCompanies") or []}
        named_ball = {i for i in ball_companies
                      if i in payload or i in admin["company"] or i in learned_ids}
        u = out["user"]
        if u["ids"] and u["named"] * 2 < u["ids"]:
            self.stops.append(f"check 10: users named {u['named']}/{u['ids']} (< half)")
        if ball_companies and len(named_ball) * 2 < len(ball_companies):
            self.stops.append(f"check 10: ball-in-court companies named {len(named_ball)}/"
                              f"{len(ball_companies)} (< half)")
        self._set(10, check(ANSWERED, f"named users {u['named']}/{u['ids']}, companies "
                            f"{out['company']['named']}/{out['company']['ids']}, roles "
                            f"{out['role']['named']}/{out['role']['ids']}; ball-in-court "
                            f"parties by kind {ball}", byKind=out,
                            ballInCourtByKind=ball, ballCompaniesNamed=len(named_ball),
                            ballCompanies=len(ball_companies), nameLikeKeys=name_keys,
                            learnedWarnings=warnings))

    def _a_11(self) -> None:
        miss = self.got.get("missing_item")
        priv = self.got.get("private_item")
        missing = {"status": miss.status} if isinstance(miss, Answer) else None
        if isinstance(priv, Answer):
            self._set(11, check(ANSWERED, f"private item by id -> {priv.status}; unknown id -> "
                                f"{missing and missing['status']}", privateStatus=priv.status,
                                missingId=missing))
        else:
            self._set(11, check(NEEDS_INPUT, "pass --private-item <id> (an item listed as "
                                "private in the ACC UI, or another company's draft); unknown "
                                f"id -> {missing and missing['status']}", missingId=missing))

    @staticmethod
    def _response_after_update(payload: dict, steps: list[dict]) -> dict | None:
        upd = _dt(payload.get("updatedAt"))
        times = [d for s in steps for d in [_dt(s.get("completedAt"))] if d] + \
            [d for s in steps for t in s.get("tasks") or [] if isinstance(t, dict)
             for d in (_dt(t.get("respondedAt")), _dt(t.get("completedAt"))) if d]
        if upd is None or not times:
            return None
        latest = max(times)
        return {"responseAfterUpdatedAt": latest > upd + timedelta(minutes=1),
                "secondsResponseMinusUpdated": round((latest - upd).total_seconds())}

    def _a_12(self) -> None:
        listed = {str(it.get("id")): it for it in self.items}
        rows = []
        for iid, p in self.steps.items():
            if iid in listed:
                r = self._response_after_update(listed[iid], p.rows)
                if r:
                    rows.append(r)
        later = sum(1 for r in rows if r["responseAfterUpdatedAt"])
        given = None
        ri = self.got.get("responded_item")
        if ri and ri.get("payload"):
            given = self._response_after_update(ri["payload"], ri["steps"])
        status = ANSWERED if (rows or given) else PARTIAL
        self._set(12, check(status, f"items whose latest response/step completion is after "
                            f"updatedAt: {later}/{len(rows)} (0 = responses move updatedAt)"
                            + ("" if given else "; --responded-item not given"),
                            itemsCompared=len(rows), responseAfterUpdated=later,
                            respondedItem=given))

    def _a_13(self) -> None:
        if not self.items:
            return
        from backend.acc.submittals import MAPPED_EXTRA_KEYS, MAPPED_KEYS, UNMAPPED_KEYS
        kf = key_fill(self.items[:FILL_SAMPLE])
        known = MAPPED_KEYS | set(UNMAPPED_KEYS) | {a for a, _, _ in MAPPED_EXTRA_KEYS.values()}
        new = sorted(k for k, v in kf["keys"].items() if v["filled"] and k not in known)
        never = sorted(k for k in MAPPED_KEYS if k not in kf["keys"])
        by_id = self.got.get("item_by_id")
        diff = None
        if isinstance(by_id, Answer) and by_id.ok:
            a, b = set(self.items[0]), set(by_id.body or {})
            diff = {"onlyInList": sorted(a - b), "onlyById": sorted(b - a)}
        self.fixtures["item_keys.json"] = {
            "note": "UCSF field coverage from the Task 0 probe (first listed items)", **kf}
        self._set(13, check(ANSWERED, f"{len(kf['keys'])} keys over {kf['sampleSize']} items; "
                            f"filled but not mapped/listed by the adapter: {new or 'none'}",
                            unmappedFilled=new, mappedNeverSeen=never, listVsById=diff,
                            personIdKeys={k: (kf["keys"].get(k) or {}).get("filled", 0)
                                          for k in ("createdBy", "updatedBy", "submittedBy",
                                                    "sentToReviewBy", "publishedBy",
                                                    "respondedBy")}))

    # ---- assumption lists

    def _a_14(self) -> None:
        A = self.assumptions
        c = self.checks
        p = self.listing
        if p is not None:
            uf = (c.get("1") or {}).get("summary", "")
            A["A1"] = verdict(HOLDS if p.ok and p.exact else (WRONG if p.ok else UNKNOWN),
                              f"paging exact {p.exact}; {uf}")
        if self.items:
            from backend.acc.submittals import STATE_MAP
            seen = Counter(str(it.get("stateId")) for it in self.items)
            unknown = {k: v for k, v in seen.items() if k not in STATE_MAP}
            meta = (self.meta.body or {}) if self.meta and self.meta.ok else {}
            A["A2"] = verdict(WRONG if unknown else HOLDS,
                              f"stateIds seen {dict(seen)}; metadata lists states: "
                              f"{_yes(any(k in meta for k in ('states', 'itemStates')))}")
        tasks = [t for p_ in self.steps.values() for s in p_.rows for t in s.get("tasks") or []
                 if isinstance(t, dict)]
        if tasks or self.items:
            types = Counter(str(t.get("assignedToType")) for t in tasks)
            wt = sum(1 for it in self.items for w in it.get("watchers") or []
                     if isinstance(w, dict) and "userType" in w)
            A["A3"] = verdict(HOLDS if types and set(types) <= {"1", "2", "3"} else
                              (UNKNOWN if not types else WRONG),
                              f"tasks.assignedToType {dict(types)}; watchers with userType {wt}")
        if self.me is not None:
            same = self.me_id == self.ctx.stored_user_id if self.ctx.stored_user_id else None
            comps = self.got.get("companies")
            adm_ids = {str(r.get("id")) for r in comps.rows} if isinstance(comps, Paged) \
                and comps.ok else set()
            ball_c = {str(x) for it in self.items for x in it.get("ballInCourtCompanies") or []}
            share = f"{len(ball_c & adm_ids)}/{len(ball_c)}" if adm_ids else "admin companies " \
                "not readable"
            A["A4"] = verdict(HOLDS if same and adm_ids and ball_c <= adm_ids else
                              (WRONG if same is False else UNKNOWN),
                              f"users/me id == stored identity: {same}; ball companies in the "
                              f"admin list: {share}")
            me = self.me.body or {}
            A["A5"] = verdict(UNKNOWN, f"users/me keys {sorted(me)}; roles {me.get('roles')}; "
                              f"companyId {_yes(filled(me.get('companyId')))}, roleIds "
                              f"{_yes(filled(me.get('roleIds')))} (permission-level meaning "
                              "needs a human)")
        steps = [s for p_ in self.steps.values() for s in p_.rows]
        if steps:
            want_s = {"id", "stepNumber", "status", "startedAt", "completedAt", "dueDate"}
            want_t = {"id", "assignedTo", "assignedToType", "status", "isRequired", "responseId",
                      "responseComment", "startedAt", "respondedAt", "completedAt", "dueDate"}
            s_keys = set().union(*(set(s) for s in steps))
            t_keys = set().union(*(set(t) for t in tasks)) if tasks else set()
            st = Counter(str(s.get("status")) for s in steps)
            inline = sum(1 for p_ in self.steps.values() for s in p_.rows if "tasks" in s)
            miss_s, miss_t = sorted(want_s - s_keys), sorted(want_t - t_keys) if tasks else []
            A["A6"] = verdict(HOLDS if not miss_s and not miss_t and set(st) <=
                              {"not-started", "in-progress", "completed"} else WRONG,
                              f"step statuses {dict(st)}; step keys missing {miss_s}; task keys "
                              f"missing {miss_t}; steps read with tasks key {inline}/"
                              f"{len(steps)} (others filled by the per-step tasks call)")
        if self.multi:
            includes = sum(1 for d in self.multi.values() if d["current"] in d["numbers"])
            want = {"revision", "receivedFromSubmitter", "receivedFromReview", "responseId",
                    "manager", "managerType"}
            r_keys = set().union(*(set(r) for d in self.multi.values()
                                   for r in d["revisions"].rows)) if self.multi else set()
            src = Counter(e["source"] + ("" if not e.get("sameAsCurrent") else " (= current)")
                          for d in self.multi.values() for e in d["past"].values())
            A["A7"] = verdict(HOLDS if includes == len(self.multi) and want <= r_keys and src and
                              not any("(= current)" in k for k in src) else WRONG,
                              f"revisions list includes current: {includes}/{len(self.multi)}; "
                              f"keys missing {sorted(want - r_keys)}; past steps from {dict(src)}")
        atts = [a for p_ in self.attachments.values() for a in p_.rows]
        if atts:
            want = {"id", "name", "categoryId", "revision", "isFileUploaded", "taskId",
                    "uploadUrn", "updatedAt"}
            keys = set().union(*(set(a) for a in atts))
            cats = Counter(str(a.get("categoryId")) for a in atts)
            up = Counter(type(a.get("isFileUploaded")).__name__ + ":" +
                         str(a.get("isFileUploaded")) for a in atts)
            urn_ok = sum(1 for a in atts if str(a.get("uploadUrn") or "").startswith(
                STORAGE_URN_PREFIX))
            A["A8"] = verdict(HOLDS if want <= keys and set(cats) <= {str(i) for i in range(1, 9)}
                              else WRONG, f"keys missing {sorted(want - keys)}; categoryId "
                              f"{dict(cats)}; isFileUploaded {dict(up)}; storage urns "
                              f"{urn_ok}/{len(atts)}")
        if self.lookups:
            st = {k: v.status for k, v in self.lookups.items()}
            keys = {k: sorted(set().union(*(set(r) for r in v.rows))) if v.rows else []
                    for k, v in self.lookups.items()}
            A["A9"] = verdict(HOLDS if all(s == 200 for s in st.values()) else WRONG,
                              f"statuses {st}; metadata {self.meta.status if self.meta else '-'}"
                              f"; keys {keys}")
        sig = self.got.get("signed")
        if sig:
            A["A10"] = verdict(HOLDS if sig.get("shape") and sig["shape"]["adapterAccepts"]
                               else (WRONG if sig["status"] == 200 else UNKNOWN),
                               f"status {sig['status']}; {sig.get('shape')}")
        if "user" in self.got or "companies" in self.got:
            st = (c.get("8") or {}).get("answer", {}).get("statuses")
            A["A11"] = verdict(HOLDS, f"Admin reads {st} (403 or 200 are both handled)")
        miss = self.got.get("missing_item")
        priv = self.got.get("private_item")
        if isinstance(priv, Answer):
            A["A12"] = verdict(HOLDS if priv.status == 403 and getattr(miss, "status", None)
                               == 404 else WRONG, f"private {priv.status}, unknown id "
                               f"{getattr(miss, 'status', None)}")
        elif isinstance(miss, Answer):
            A["A12"] = verdict(NEEDS_INPUT, f"unknown id -> {miss.status}; private needs "
                               "--private-item")
        if self.me_id and (self.steps or self.items):
            from backend.acc.submittals import linked_parties
            links: set = set()
            for it in self.items[:FILL_SAMPLE]:
                p_ = self.steps.get(str(it.get("id")))
                links |= linked_parties({**it, "steps": p_.rows if p_ else []}, self.me_id)
            for v in (self.got.get("nya_items") or {}).values():
                links |= linked_parties({**(v["payload"] or {}), "steps": v["steps"]},
                                        self.me_id)
            for d in self.multi.values():
                links |= linked_parties({"steps": [s for e in d["past"].values()
                                                   for s in e["steps"]]}, self.me_id)
            by_keys = sorted({k for t in tasks for k in t if k.endswith("By")})
            if self.got.get("admin_refused_no_ids") and not links:
                self.stops.append("check 8: Admin reads refused, Submittals users/me carries no "
                                  "company/role id and no payload links NYA's user to one (only "
                                  "direct-user tasks match automatically)")
            A["A13"] = verdict(HOLDS if links else UNKNOWN,
                               f"links found {len(links)} ({sorted(k for k, _ in links)}); task "
                               f"*By keys seen {by_keys}")
        person = ((c.get("13") or {}).get("answer") or {}).get("personIdKeys")
        if person is not None:
            A["personIdKeys"] = verdict(UNKNOWN, f"fill over the first items {person}: decide "
                                        "whether one must be a column before switch-on")
        n = len([k for k in A if k.startswith("A")])
        self._set(14, check(ANSWERED if n else "skipped", f"A1-A13: {n} answered; see "
                            "assumptions", verdicts={k: v["verdict"] for k, v in A.items()}))

    def _a_15(self) -> None:
        A = self.assumptions
        s = self.got.get("state_filters") or {}
        open_ans = s.get("stateId=open,list")
        alt = s.get("stateId=open (repeated key)")
        expected = sum(1 for it in self.items if str(it.get("stateId")) in OPEN_STATE_IDS)
        if open_ans:
            def ok(a):
                return a and a["status"] == 200 and a["total"] == expected and \
                    set(a["stateIds"]) <= set(OPEN_STATE_IDS)
            A["S1"] = verdict(HOLDS if ok(open_ans) or ok(alt) else WRONG,
                              f"comma list -> {open_ans['status']} total {open_ans['total']}"
                              + (f"; repeated key -> {alt['status']} total {alt['total']}"
                                 if alt else "") + f"; open items in the list {expected}"
                              + ("; set OPEN_STATE_FILTER_PROVED = True" if ok(open_ans) or ok(alt)
                                 else ""))
            void = s["stateId=void"]
            lists = void["status"] == 200 and (void["total"] or 0) > 0 and \
                set(void["stateIds"]) <= {"void"}
            A["S2"] = verdict(HOLDS if lists else WRONG,
                              f"stateId=void -> {void['status']} total {void['total']} "
                              f"{void['stateIds']}" + ("; set VOID_LIST_PROVED = True"
                                                       if lists else ""))
        if "A12" in A:
            A["S3"] = A["A12"]
        c12 = (self.checks.get("12") or {}).get("answer")
        if c12:
            moved = c12["responseAfterUpdated"] == 0 and c12["itemsCompared"] > 0
            A["S4"] = verdict(HOLDS if moved else (WRONG if c12["responseAfterUpdated"] else
                                                   UNKNOWN),
                              f"{c12['responseAfterUpdated']}/{c12['itemsCompared']} items with a "
                              "response after updatedAt" + ("" if moved else
                                                            "; files_sig must add task times"))
        c1 = (self.checks.get("1") or {}).get("answer")
        if c1:
            last = list(c1["windows"].values())[-1]
            A["S5"] = verdict(HOLDS if last["match"].startswith("UTC") else
                              (WRONG if last["match"] in ("Pacific", "ignored") else UNKNOWN),
                              f"match {last['match']}; updatedAt formats {c1['updatedAtFormat']}")
        if self.multi:
            calls = [d["calls"] for d in self.multi.values()]
            avg = sum(calls) / len(calls)
            total = self.listing.total if self.listing else None
            first = round((total or 0) * avg) if total else None
            A["S6"] = verdict(UNKNOWN, f"calls per multi-revision item avg {avg:.1f} "
                              f"(min {min(calls)}, max {max(calls)}); first crawl ~{first} calls (~"
                              f"{(first or 0) / 200:.0f} min at 200/min, "
                              f"{(first or 0) / 350:.0f} min at 350/min): recompute the caps")
        if self.items:
            from backend.acc.submittals import STATE_MAP
            unknown = sorted({str(it.get("stateId")) for it in self.items
                              if str(it.get("stateId")) not in STATE_MAP})
            A["S7"] = verdict(HOLDS if not unknown else WRONG,
                              f"unknown stateIds {unknown or 'none'}")
        c10 = (self.checks.get("10") or {}).get("answer")
        if c10:
            A["S8"] = verdict(UNKNOWN, f"ball-in-court companies named "
                              f"{c10['ballCompaniesNamed']}/{c10['ballCompanies']} "
                              f"(learned {c10['byKind']['company']['learned']})")
        n = len([k for k in A if k.startswith("S")])
        self._set(15, check(ANSWERED if n else "skipped", f"S1-S8: {n} answered",
                            verdicts={k: A[k]["verdict"] for k in A if k.startswith("S")}))

    def _a_16(self) -> None:
        A = self.assumptions
        off = self.got.get("tool_off")
        A["T1"] = verdict(ANSWERED, f"tool-off project items -> {off['status']}") if off else \
            verdict(NEEDS_INPUT, "pass --tool-off-project <platform project id>")
        A["T2"] = verdict(NEEDS_INPUT, "needs an ACC account without Submittals access (a "
                          "second connection); not run by the probe")
        ms = self.timing_ms.get("account")
        if ms is not None:
            A["T3"] = verdict(HOLDS if ms <= 1500 else WRONG, f"users/me + admin users/{{me}} "
                              f"took {ms:.0f} ms (account() adds one items page when the "
                              "company stays unknown)")
        self._set(16, check(PARTIAL if not off else ANSWERED, "T1 "
                            f"{A['T1']['verdict']}, T2 needs input, T3 "
                            f"{A.get('T3', {}).get('verdict', '-')}",
                            verdicts={k: A[k]["verdict"] for k in ("T1", "T2", "T3") if k in A}))

    def _a_17(self) -> None:
        A = self.assumptions
        specs = self.lookups.get("specs")
        if specs is not None:
            dash = sum(1 for r in specs.rows if " - " in str(r.get("identifier") or ""))
            with_id = sum(1 for r in self.items if filled(r.get("specIdentifier")))
            A["C1"] = verdict(HOLDS if specs.ok and not dash else (WRONG if dash else UNKNOWN),
                              f"specs {len(specs.rows)} ({specs.status}); identifiers holding "
                              f"' - ': {dash}; items with specIdentifier {with_id}/"
                              f"{len(self.items)}")
        packages = self.lookups.get("packages")
        if packages is not None:
            titles = Counter(str(r.get("title") or r.get("identifier") or "")
                             for r in packages.rows)
            dup = sum(1 for v in titles.values() if v > 1)
            ids_only = sum(1 for r in self.items if filled(r.get("packageId")) and not
                           filled(r.get("packageTitle")))
            A["C2"] = verdict(HOLDS if not dup else WRONG,
                              f"packages {len(packages.rows)}, duplicate names {dup}; items "
                              f"with a package id but no title {ids_only}")
        A["C3"] = verdict(NEEDS_INPUT, "ask the UCSF PMs whether a scope on Ball in court / "
                          "Reviewers is needed")
        A["C4"] = verdict(NEEDS_INPUT, "compare stored parties across syncs over time")
        self._set(17, check(PARTIAL, "C1 "
                            f"{A.get('C1', {}).get('verdict', '-')}, C2 "
                            f"{A.get('C2', {}).get('verdict', '-')}, C3/C4 need input",
                            verdicts={k: A[k]["verdict"] for k in ("C1", "C2", "C3", "C4")
                                      if k in A}))

    def _a_18(self) -> None:
        from backend.acc.submittals import item_number
        A = self.assumptions
        tasks = [t for p in self.steps.values() for s in p.rows for t in s.get("tasks") or []
                 if isinstance(t, dict)]
        if tasks:
            shapes = Counter(value_type(t.get("dueDate")) if filled(t.get("dueDate")) else "empty"
                             for t in tasks)
            A["V1"] = verdict(HOLDS if set(shapes) <= {"date", "empty", "datetime"} else WRONG,
                              f"task dueDate shapes {dict(shapes)}")
        if self.items:
            unnumbered = sum(1 for it in self.items if item_number(it) is None)
            A["V2"] = verdict(HOLDS, f"unnumbered items {unnumbered}/{len(self.items)}")
        c10 = (self.checks.get("10") or {}).get("answer")
        if c10:
            pay = sum(v["payload"] for v in c10["byKind"].values())
            A["V3"] = verdict(HOLDS if pay == 0 else WRONG,
                              f"ids named by the payload {pay}; name-like keys "
                              f"{c10['nameLikeKeys']}")
        A["V4"] = verdict(NEEDS_INPUT, "rerun `poetry run pytest -m timing "
                          "tests/test_views_submittals.py` on the real payloads")
        self._set(18, check(PARTIAL, ", ".join(f"{k} {A[k]['verdict']}" for k in
                                               ("V1", "V2", "V3", "V4") if k in A),
                            verdicts={k: A[k]["verdict"] for k in ("V1", "V2", "V3", "V4")
                                      if k in A}))

    def _a_19(self) -> None:
        A = self.assumptions
        rel = self.got.get("relist")
        if rel:
            a, b = rel
            na = [str(x.get("name")) for x in a.rows]
            nb = [str(x.get("name")) for x in b.rows]
            dup = sum(v - 1 for v in Counter(na).values() if v > 1)
            A["D1"] = verdict(HOLDS if na == nb else WRONG,
                              f"two listings same names in the same order: {_yes(na == nb)}; "
                              f"{len(na)} files, duplicate names {dup}")
        atts = [x for p in self.attachments.values() for x in p.rows]
        if atts:
            not_up = sum(1 for x in atts if str(x.get("isFileUploaded")).lower() != "true")
            most = max(len(p.rows) for p in self.attachments.values())
            A["D2"] = verdict(UNKNOWN, f"isFileUploaded false {not_up}/{len(atts)}")
            A["D3"] = verdict(UNKNOWN, f"2 calls per file + 1 listing; largest item here "
                              f"{most} files -> {2 * most + 1} calls")
        sig = self.got.get("signed")
        if sig:
            A["D4"] = verdict(HOLDS if sig["status"] in (200, 403) else WRONG,
                              f"signeds3download -> {sig['status']}")
        self._set(19, check(ANSWERED if "D1" in A else PARTIAL, ", ".join(
            f"{k} {A[k]['verdict']}" for k in ("D1", "D2", "D3", "D4") if k in A) or "no files",
            verdicts={k: A[k]["verdict"] for k in ("D1", "D2", "D3", "D4") if k in A}))

    def _a_20(self) -> None:
        A = self.assumptions
        exact = [e for d in self.multi.values() for e in d["exact"]] + \
            [p.exact for p in self.steps.values()]
        if exact:
            bad = sum(1 for e in exact if e is False)
            A["R1"] = verdict(HOLDS if not bad else WRONG,
                              f"per-item paged reads with an inexact total: {bad}/{len(exact)}")
        n429 = self.t.statuses.get(429, 0)
        A["R2"] = verdict(UNKNOWN, f"429 answers seen {n429} (per-token limiting needs a load "
                          "test; not provoked)")
        atts = [x for p in self.attachments.values() for x in p.rows]
        not_up = sum(1 for x in atts if str(x.get("isFileUploaded")).lower() != "true")
        A["R3"] = verdict(HOLDS if not_up else UNKNOWN,
                          f"isFileUploaded false {not_up}/{len(atts)} (turning true later: "
                          "rerun the probe later)")
        A["R4"] = verdict(NOT_PROBE, "deploy procedure: switch on only after the previous API "
                          "instance is gone")
        self._set(20, check(PARTIAL, ", ".join(f"{k} {A[k]['verdict']}" for k in
                                               ("R1", "R2", "R3", "R4") if k in A),
                            verdicts={k: A[k]["verdict"] for k in ("R1", "R2", "R3", "R4")
                                      if k in A}))


def _int(v) -> int | None:
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _roles_status(roles) -> int | None:
    """The hq roles read answers a JSON list, which AccClient reports as 502 'unexpected JSON
    body type list': that is a 200 the client cannot read."""
    if not isinstance(roles, Answer):
        return None
    if roles.status == 502 and "body type list" in roles.text:
        return 200
    return roles.status


def _error_body(a: Answer) -> dict:
    try:
        body = json.loads(a.text) if a.text else {}
    except ValueError:
        body = {"text": a.text[:2000]}
    if not isinstance(body, dict):
        body = {"body": body}
    return {"status": a.status, "body": body}


# ---------------------------------------------------------------- output

def format_report(report: dict) -> str:
    """The concise printed form: one line per check, then the assumption verdicts and stops."""
    lines = [f"Submittals probe, project {report['project']}: {report['calls']['total']} calls "
             f"(cap {report['calls']['cap']}), statuses {report['calls']['statuses']}"]
    for n, c in report["checks"].items():
        lines.append(f"  check {int(n):>2} [{c['status']}] {c['summary']}")
    if report["assumptions"]:
        lines.append("Assumptions:")
        for k, v in report["assumptions"].items():
            lines.append(f"  {k:<12} {v['verdict']:<18} {v['evidence']}")
    for s in report["stops"]:
        lines.append(f"STOP: {s}")
    for s in report["notes"]:
        lines.append(f"note: {s}")
    return "\n".join(lines)


def anonymized_outputs(probe: Probe, anon: Anonymizer) -> tuple[dict, dict]:
    """(fixtures, report), anonymized with one stable table."""
    fixtures = {name: anon.anonymize(body, FIXTURE_HINTS.get(name, "id"))
                for name, body in probe.fixtures.items()}
    return fixtures, anon.anonymize(probe.report(), "id")


def write_fixtures(fixtures: dict, out: Path) -> tuple[list[str], list[str]]:
    """Write each fixture unless it would leak (`fixture_leaks`). (written, refused)."""
    out.mkdir(parents=True, exist_ok=True)
    written, refused = [], []
    for name, body in sorted(fixtures.items()):
        text = json.dumps(body, indent=2, ensure_ascii=False, default=str) + "\n"
        leaks = fixture_leaks(text)
        if leaks:
            refused.append(f"{name}: {', '.join(leaks)}")
            continue
        (out / name).write_text(text, encoding="utf-8")
        written.append(name)
    return written, refused


# ---------------------------------------------------------------- CLI

def _ids_arg(value: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python scripts/probe_submittals.py",
        description="Read-only ACC Submittals probe (GET only; local database only).")
    p.add_argument("--project", required=True, help="our project id")
    p.add_argument("--out", default=None, metavar="DIR",
                   help="fixture directory (default tests/fixtures/submittals; needs "
                        "--anonymize when inside tests/)")
    p.add_argument("--anonymize", action="store_true",
                   help="replace ids/names/emails with stable fakes; strip URLs, urns, x-amz")
    p.add_argument("--report", default=None, metavar="PATH", help="write the report as JSON")
    p.add_argument("--nya-items", type=_ids_arg, default=(), metavar="ID,ID,...",
                   help="check 5: ~20 open item ids that show NYA in the ACC UI")
    p.add_argument("--private-item", default=None, metavar="ID",
                   help="check 11: an item id the account cannot see")
    p.add_argument("--responded-item", default=None, metavar="ID",
                   help="check 12: an item with a recent review response")
    p.add_argument("--tool-off-project", default=None, metavar="PLATFORM_PROJECT_ID",
                   help="T1: an ACC project whose Submittals tool is off")
    p.add_argument("--max-calls", type=int, default=MAX_CALLS, metavar="N",
                   help=f"call cap (default {MAX_CALLS})")
    p.epilog = "Exit 0 done (stops are listed), 1 the probe could not run, 2 refused."
    return p


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_calls < 1 or args.max_calls > 2000:
        print("--max-calls must be 1-2000", file=sys.stderr)
        return 2
    root = _repo_root()
    out = Path(args.out) if args.out else root / "tests" / "fixtures" / "submittals"
    out = out if out.is_absolute() else (Path.cwd() / out)
    in_tests = (root / "tests").resolve() in out.resolve().parents or \
        out.resolve() == (root / "tests").resolve()
    write = args.anonymize or (args.out is not None and not in_tests)
    if args.out is not None and in_tests and not args.anonymize:
        print("refused: fixtures under tests/ must be anonymized (--anonymize)", file=sys.stderr)
        return 2

    from backend.acc import submittals as acc_submittals
    from backend.acc.client import SUBMITTALS_RATE_PAUSE, TOKEN_URL, AccClient
    from backend.settings import Settings, is_local_host

    settings = Settings.from_env(require_entra=False)
    if not is_local_host(settings.pg_host):
        print(f"refused: PG_HOST {settings.pg_host!r} is not a local database (the probe "
              "reads the local database only)", file=sys.stderr)
        return 2
    from backend.pg_store import open_store

    acc_submittals.set_process_rate(acc_submittals.CLI_PER_MINUTE)
    store, pool = open_store(settings)
    try:
        project = store.get_project(args.project)
        if project is None:
            print(f"refused: project {args.project!r} not found", file=sys.stderr)
            return 2
        conn = project.get("connector_settings") or {}
        platform = conn.get("project_id")
        ident = store.get_acc_identity(args.project)
        if not platform or not ident or not ident.get("connected"):
            print("refused: the project has no platform project or no connected ACC account "
                  "(connect ACC once in the local app)", file=sys.stderr)
            return 2
        import requests
        session = GetOnlySession(requests.Session(), TOKEN_URL)
        client = AccClient(settings, store, args.project, platform, http=session)
        transport = ProbeTransport(client.request, platform, max_calls=args.max_calls,
                                   take=acc_submittals.SUBMITTALS_BUCKET.take,
                                   submittals_pause=SUBMITTALS_RATE_PAUSE)
        people = store.get_people(args.project)
        companies = store.get_companies(args.project)
        ctx = ProbeContext(
            project_id=args.project, platform_id=platform, hub_id=conn.get("hub_id") or "",
            region=conn.get("region") or "", stored_user_id=ident.get("user_id"),
            people=people, user_companies=companies,
            names=tuple(x for x in [project.get("name"), conn.get("name"), ident.get("name"),
                                    *people.values(), *companies.values()] if x))
        opts = ProbeOptions(nya_items=args.nya_items, private_item=args.private_item,
                            responded_item=args.responded_item,
                            tool_off_project=args.tool_off_project)
        probe = Probe(transport, ctx, opts)
        try:
            probe.run()
        except AccAuthExpired:
            print("the ACC connection expired: reconnect ACC in the local app", file=sys.stderr)
            return 1
        if session.token_refreshes:
            probe.notes.append(f"OAuth token refreshes (POST to the token endpoint): "
                               f"{session.token_refreshes}")
        if args.anonymize:
            known = {ctx.platform_id: "project-0001", ctx.hub_id: "account-0001"}
            if probe.me_id:
                known[probe.me_id] = "user-nya-1"
            u = probe.got.get("user")
            if isinstance(u, Answer) and u.ok and filled((u.body or {}).get("companyId")):
                known[str(u.body["companyId"])] = "company-nya"
            anon = Anonymizer(known=known, names=[*ctx.names, *probe.names_seen])
            fixtures, report = anonymized_outputs(probe, anon)
        else:
            fixtures, report = probe.fixtures, probe.report()
        print(format_report(report), flush=True)
        if write:
            written, refused = write_fixtures(fixtures, out)
            print(f"fixtures written to {out}: {', '.join(written) or 'none'}")
            for r in refused:
                print(f"fixture NOT written (would leak): {r}", file=sys.stderr)
        if args.report:
            path = Path(args.report)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
            print(f"report written to {path}")
        return 0
    finally:
        pool.close()


__all__ = ["Anonymizer", "GetOnlySession", "NotAGet", "CallBudgetExceeded", "Probe",
           "ProbeContext", "ProbeOptions", "ProbeTransport", "assert_get", "fixture_leaks",
           "format_report", "key_fill", "signed_url_shape", "updated_filter_verdict", "main"]
