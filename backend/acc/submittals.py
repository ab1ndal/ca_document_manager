"""ACC Submittals adapter (`AccSubmittalSource`): ACC payloads -> the neutral types of
`backend.sources.submittals` (submittals plan, Task 5).

ACC ids and enum values (`stateId`, `statusId`, `categoryId`, `assignedToType`, URNs) live only
in this module and in the stored raw payload (`data.source.raw`).

Task 0 (live read-only probe) answers
-------------------------------------
Measured on the UCSF project on 2026-12-07 (164 read-only calls; anonymized payloads in
`tests/fixtures/submittals/`). Each assumption with its verdict:

- A1 holds. `GET items`: `limit` 1-50, `offset`, `pagination.totalResults` (2,969 items);
  `filter[updatedAt]` takes `YYYY-MM-DD..YYYY-MM-DD` and is honoured (UTC `Z` times). BUT
  check 6: paging without a sort is NOT stable (limit 50 over 60 pages: 2,969 rows, 342 of
  them repeats, so ~342 items never seen). The adapter sends `sort=id asc` (`LIST_SORT`, a
  documented sort field, not yet proved live: a 400 answer drops it for the adapter's
  lifetime) and the sync dedupes by id and recovers a short list per state
  (`sync_submittals.Run.list_and_upsert`).
- A2 holds. `stateId` values seen: `draft, sbc-1, mgr-1, rev, mgr-2, sbc-2` (+ `void` through
  the void filter); `GET metadata` does not list state words, so `ACC_STATE_WORDS` stay ours.
- A3 holds. Party types `1` user, `2` company, `3` role; every UCSF review task (125/125) and
  ball-in-court party (50/50) is a user (`assignedToType` "1").
- A4 partly. `users/me` id == the stored identity's id (checked by `_check_identity`). The
  company / role id spaces stay unproved: Admin companies answer 404. UCSF needs none (user
  decision: the connected NYA Team account represents NYA; matching it is enough).
- A5 holds as assumed. Submittals `users/me` carries only `id`, `permittedActions`, `roles`
  (["2", "1"]: permission levels, never parties); no `companyId` / `roleIds`.
- A6 corrected. `GET items/{id}/steps` = the current revision's steps (`id`, `stepNumber`,
  `status`, `dueDate`, ...), tasks inline in 72/72 steps (a step without the `tasks` key still
  gets them from `items/{id}/steps/{stepId}/tasks`; an empty `tasks: []` is trusted). Tasks
  carry NO `dueDate` (125/125 empty) but `stepDueDate`: a task's due date is its `dueDate`,
  else `stepDueDate`, else its step's `dueDate` (blank when none).
- A7 corrected. `GET items/{id}/revisions` lists only the PAST revisions (0/10 included the
  current one), each with its steps inline (13/13: `steps[]` with `stepId`, tasks with
  `taskId`, no `status` keys: derived from `completedAt` / `startedAt`). The current revision
  is the item's `revision`, with the item's dates / response / manager and the steps of
  `items/{id}/steps`. No `filter[revision]` read is used.
- A8 holds. Attachments: `id`, `name`, `categoryId` 1-8, `revision`, `isFileUploaded` (bool;
  120/121 true), `taskId`, `uploadUrn` (121/121), `updatedAt`.
- A9 holds. `GET responses` (8: `value`, `categoryId`, `isActive`), `item-types` (162),
  `specs` (300), `packages` (275, with 25 duplicate titles: package options are keyed by
  id, a duplicate title gets its package number, `package_labels`).
- A10 holds. `signeds3download` answers an https `*.amazonaws.com` URL.
- A11 holds. Admin `users/{id}` and the users list answer 403, `companies` 404 (a note).
- A12 needs input: an unknown id answers 404; no private item was available to the probe.
- A13 unknown: no company / role link found (none needed at UCSF, A3).
- Check 13: the filled item keys `ballInCourt` and `customAttributes` and the person-id keys
  (`createdBy`, `updatedBy`, `submittedBy`, `sentToReviewBy`, `publishedBy`, `respondedBy`)
  are stored in the raw payload, not mapped (`UNMAPPED_KEYS` says why).

Cost (check 9): an item's detail read = 1 revisions call (past revisions, steps inline) + 1
steps call (current revision, tasks inline); with the 1 attachments call, 3.0 calls per
multi-revision item. A first crawl of UCSF's 2,969 items is ~8,907 calls (~45 min at the
CLI's 200/min, ~25 min at the server's 350/min).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from datetime import date, datetime, timezone
from typing import Callable
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from backend.acc.client import STORAGE_URN_PREFIX, AccClient, redact_url, safe_filename
from backend.errors import AccError
from backend.sources.paging import page_verified
from backend.sources.submittals import (ItemPage, Party, ResponseOption, ReviewStep,
                                        ReviewTask, Revision, SourceAccount, SourceError,
                                        SubmittalFile, SubmittalLookups, SubmittalRecord)

logger = logging.getLogger(__name__)

NAME = "acc"
PAGE_LIMIT = 50  # ACC's max for every Submittals list (never client.PAGE_LIMIT=200)
INCOMPLETE_READ = "incomplete_read"  # a per-item list read short of its total (SourceError reason)
ADMIN_PAGE_LIMIT = 200
PACIFIC = ZoneInfo("America/Los_Angeles")

# ------------------------------------------------------------ rate (one bucket per process)

SERVER_PER_MINUTE = 350
CLI_PER_MINUTE = 200


class RateBucket:
    """A token bucket: `per_minute` calls a minute, a burst of at most one minute's worth.
    `take()` reserves one call and sleeps (outside the lock) until it is due."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self._lock = threading.Lock()
        self.clock = clock
        self.sleep = sleep
        self.per_minute = int(per_minute)
        self._tokens = float(per_minute)
        self._at = clock()

    def set_rate(self, per_minute: int) -> None:
        with self._lock:
            self._refill()
            self.per_minute = int(per_minute)
            self._tokens = min(self._tokens, float(per_minute))

    def _refill(self) -> None:
        now = self.clock()
        if now > self._at:
            self._tokens = min(float(self.per_minute),
                               self._tokens + (now - self._at) * self.per_minute / 60.0)
        self._at = now

    def take(self) -> float:
        """Reserve one call; returns the seconds slept (0 when one was free)."""
        with self._lock:
            self._refill()
            self._tokens -= 1.0
            wait = 0.0 if self._tokens >= 0 else -self._tokens * 60.0 / self.per_minute
        if wait > 0:
            self.sleep(wait)
        return wait


SUBMITTALS_BUCKET = RateBucket(SERVER_PER_MINUTE)


def set_process_rate(per_minute: int) -> None:
    """The process's Submittals rate: SERVER_PER_MINUTE in the server, CLI_PER_MINUTE in a CLI
    (called once at its start), so a server plus one CLI stays under ACC's 600/min per app."""
    SUBMITTALS_BUCKET.set_rate(per_minute)


def crawl_workers(now: datetime) -> int:
    """Submittal crawl workers: 2 by day (06-20 Pacific), 3 at night, so RFI crawls keep at
    least 5 of the 8 ACC permits."""
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(PACIFIC)
    return 2 if 6 <= local.hour < 20 else 3


# ------------------------------------------------------------ ACC words -> neutral words

STATE_MAP = {"draft": "draft", "sbc-1": "awaiting_submission", "mgr-1": "submitted",
             "rev": "in_review", "mgr-2": "reviewed", "sbc-2": "closed", "void": "void"}
ACC_STATE_WORDS = {"draft": "Draft", "sbc-1": "Waiting for Submission",
                   "mgr-1": "Open - Submitted", "rev": "Open - In Review",
                   "mgr-2": "Open - Reviewed", "sbc-2": "Closed", "void": "Voided"}
PARTY_TYPES = {"1": "user", "2": "company", "3": "role"}
TASK_STATUS = {"not-started": "not_started", "in-progress": "in_progress",
               "completed": "completed"}
# `GET metadata` responseCategories (Task 0): 1 Approved, 2 Rejected, 3 Revise and Resubmit
# (the APS page had 2 and 3 the other way round).
RESPONSE_CATEGORY = {"1": "approved", "2": "rejected", "3": "revise_resubmit"}
FILE_CATEGORY = {"1": "submission", "2": "for_review", "3": "review_response",
                 "4": "final_response", "5": "previous_submission", "6": "previous_for_review",
                 "7": "previous_review_response", "8": "previous_final_response"}
# The items list sort (check 6: unsorted paging repeats and skips rows). `id` is a documented
# sort field of `GET items`; a 400 answer drops it (logged) and the sync's dedupe + per-state
# recovery still finds every item.
LIST_SORT = "id asc"
ACC_STATE_OF = {neutral: acc for acc, neutral in STATE_MAP.items()}
SIGNED_URL_HOST_SUFFIXES = (".amazonaws.com", ".autodesk.com")  # assumption A10

# ------------------------------------------------------------ field coverage (Review Focus 21)

# Item payload keys read into a named field (or used to resolve one).
MAPPED_KEYS = frozenset({
    "customIdentifier", "customIdentifierHumanReadable", "title", "description", "revision",
    "specId", "specIdentifier", "specTitle", "packageId", "packageTitle", "packageIdentifier",
    "typeId", "priority", "dueDate", "requiredOnJobDate", "requiredApprovalDate",
    "submitterDueDate", "managerDueDate", "leadTime", "receivedFromSubmitter", "sentToReview",
    "receivedFromReview", "respondedAt", "createdAt", "publishedDate", "updatedAt",
    "ballInCourtUsers", "ballInCourtCompanies", "ballInCourtRoles", "manager", "managerType",
    "subcontractor", "subcontractorType", "watchers", "responseId", "responseComment",
})
# extra key -> (ACC key, type, display name); flattened into the record JSON as they are.
MAPPED_EXTRA_KEYS: dict[str, tuple[str, str, str]] = {
    "systemNumber": ("identifier", "int", "System number"),
    "subsection": ("subsection", "string", "Subsection"),
    "packageSpecSection": ("packageSpecIdentifier", "string", "Package spec section"),
    "requiredSubmissionDate": ("requiredDate", "date", "Required submission date"),
    "sentToSubmitterAt": ("sentToSubmitter", "datetime", "Sent to submitter"),
    "ballInCourtRole": ("ballInCourtType", "string", "Ball in court role"),
}
_EXTRA_ACC_KEYS = frozenset(acc for acc, _, _ in MAPPED_EXTRA_KEYS.values())
# Payload keys never shown, each with its reason.
UNMAPPED_KEYS: dict[str, str] = {
    "id": "item id, never shown (no ids in UI); kept as the record's source id",
    "projectId": "the platform project id, never shown",
    "customIdentifierSort": "ACC's sort helper; numberSort is computed from the number",
    "stateId": "mapped to the neutral state word",
    "statusId": "ACC's coarse status, mapped through the neutral state word",
    "categoryId": "mapped to the neutral response / file category word",
    "folderUrn": "storage id, never shown (no ids in UI)",
    "revisionsFoldersUrns": "storage ids per revision, never shown (no ids in UI)",
    "permittedActions": "per-user permission flags, not item data (stripped from raw)",
    "permittedAttributes": "per-user permission flags, not item data",
    "createdBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "updatedBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "submittedBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "sentToReviewBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "publishedBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "respondedBy": "person id; a name column needs the people lookup (follow-up), kept in raw",
    "ballInCourt": "undocumented; filled on 3/50 UCSF items (closed ones) with an id that "
                   "differs from ballInCourtUsers (an earlier holder); the current holders are "
                   "ballInCourtUsers / Companies / Roles: never a party, kept in raw",
    "customAttributes": "project custom fields ([{id, type, name, value: [{value, "
                        "isRemoved}]}], e.g. an Increment field); submittal custom fields "
                        "have no catalog yet (follow-up), kept in raw",
}
_KNOWN_KEYS = MAPPED_KEYS | _EXTRA_ACC_KEYS | frozenset(UNMAPPED_KEYS)

_UNSPECIFIED = "Unspecified"
_NUMBER_LAST = chr(0xFFFF)  # sorts after every number key


def _filled(value) -> bool:
    return value not in (None, "", [], {})


def unmapped_filled(payload: dict) -> tuple[str, ...]:
    """Filled payload keys this adapter neither maps nor lists (a new ACC field: loud)."""
    return tuple(sorted(k for k, v in (payload or {}).items()
                        if k not in _KNOWN_KEYS and _filled(v)))


def _dt(value) -> datetime | None:
    if not _filled(value):
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        if len(text) == 10:
            return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        out = datetime.fromisoformat(text)
        return out if out.tzinfo else out.replace(tzinfo=timezone.utc)
    except ValueError:
        logger.warning("submittals: unreadable date-time value kept in raw only")
        return None


def _date(value) -> date | None:
    if not _filled(value):
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        logger.warning("submittals: unreadable date value kept in raw only")
        return None


def _int(value) -> int | None:
    if not _filled(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _bool(value) -> bool:
    return value is True or str(value).strip().lower() == "true"


def number_sort(number: str | None) -> str:
    """A natural sort key of a number (digit runs zero-padded); unnumbered items last."""
    if not number:
        return _NUMBER_LAST
    return "".join(p.zfill(10) if p.isdigit() else p.casefold()
                   for p in re.split(r"(\d+)", number))


def item_number(payload: dict) -> str | None:
    """The shown number; None for an unnumbered item (`customIdentifier` null, or the
    human-readable number "Unspecified" / "...-Unspecified")."""
    human = _str(payload.get("customIdentifierHumanReadable"))
    if not _filled(payload.get("customIdentifier")) or human is None:
        return None
    if human == _UNSPECIFIED or human.endswith(f"-{_UNSPECIFIED}"):
        return None
    return human


def _party(source_id, type_value) -> Party | None:
    sid = _str(source_id)
    kind = PARTY_TYPES.get(str(type_value).strip()) if type_value is not None else None
    if sid is None or kind is None:
        return None
    return Party(kind, sid)


def _ids(value) -> list[str]:
    """Ids of a list of ids (or of `{"id": ...}` objects)."""
    out = []
    for v in value or []:
        sid = _str(v.get("id")) if isinstance(v, dict) else _str(v)
        if sid:
            out.append(sid)
    return out


def record_from_acc(payload: dict, *, state_words: dict[str, str] | None = None,
                    specs: dict[str, str] | None = None) -> SubmittalRecord:
    """One ACC item payload -> SubmittalRecord. `state_words` (ACC state id -> word), `specs`
    (ACC id -> name) resolve values the payload carries only as ids. The package is stored as
    its id (`packageId`; titles are not unique, check C2): the views name it from the stored
    `packages` lookup (`package_labels`), else the payload's `packageTitle` (raw)."""
    p = payload or {}
    state_id = _str(p.get("stateId"))
    number = item_number(p)
    ball = tuple(
        [Party("user", s) for s in _ids(p.get("ballInCourtUsers"))]
        + [Party("company", s) for s in _ids(p.get("ballInCourtCompanies"))]
        + [Party("role", s) for s in _ids(p.get("ballInCourtRoles"))])
    watchers = tuple(w for w in (
        _party(x.get("id"), x.get("userType") if x.get("userType") is not None
               else x.get("type"))
        for x in (p.get("watchers") or []) if isinstance(x, dict)) if w is not None)
    spec_section = _str(p.get("specIdentifier"))
    if spec_section is None and p.get("specId") and specs:
        spec_section = specs.get(str(p["specId"]))
    package = _str(p.get("packageId"))
    extra = {}
    for key, (acc_key, kind, _) in MAPPED_EXTRA_KEYS.items():
        raw_value = p.get(acc_key)
        if kind == "int":
            extra[key] = _int(raw_value)
        elif kind == "date":
            extra[key] = _date(raw_value)
        elif kind == "datetime":
            extra[key] = _dt(raw_value)
        else:
            extra[key] = _str(raw_value)
    words = state_words if state_words is not None else ACC_STATE_WORDS
    return SubmittalRecord(
        source=NAME,
        source_id=str(p.get("id") or ""),
        number=number,
        number_sort=number_sort(number),
        title=_str(p.get("title")),
        description=_str(p.get("description")),
        state=STATE_MAP.get(state_id or "", "unknown"),
        status_label=words.get(state_id or "") if state_id else None,
        revision=_int(p.get("revision")),
        spec_section=spec_section,
        spec_title=_str(p.get("specTitle")),
        package=package,
        type_key=_str(p.get("typeId")),
        priority=_str(p.get("priority")),
        due_date=_date(p.get("dueDate")),
        required_on_site_date=_date(p.get("requiredOnJobDate")),
        received_from_submitter=_dt(p.get("receivedFromSubmitter")),
        updated_at=_dt(p.get("updatedAt")),
        ball_in_court=ball,
        manager=_party(p.get("manager"), p.get("managerType")),
        subcontractor=_party(p.get("subcontractor"), p.get("subcontractorType")),
        watchers=watchers,
        response_key=_str(p.get("responseId")),
        response_comment=_str(p.get("responseComment")),
        responded_at=_dt(p.get("respondedAt")),
        created_at=_dt(p.get("createdAt")),
        published_at=_dt(p.get("publishedDate")),
        required_approval_date=_date(p.get("requiredApprovalDate")),
        submitter_due_date=_date(p.get("submitterDueDate")),
        manager_due_date=_date(p.get("managerDueDate")),
        lead_time_days=_int(p.get("leadTime")),
        sent_to_review_at=_dt(p.get("sentToReview")),
        returned_at=_dt(p.get("receivedFromReview")),
        extra=extra,
        unmapped_filled=unmapped_filled(p),
        raw=dict(p),
    )


def _task_status(value) -> str:
    return TASK_STATUS.get(str(value or "").strip().lower(), "unknown")


def _status_of(row: dict) -> str:
    """A step / task status: ACC's `status` when the payload carries it (current revision),
    else (past revisions, inline in `revisions`: no `status` key) from its times."""
    if "status" in row:
        return _task_status(row.get("status"))
    if _filled(row.get("completedAt")):
        return "completed"
    if _filled(row.get("startedAt")):
        return "in_progress"
    return "not_started"


def task_from_acc(t: dict, step_due=None) -> ReviewTask | None:
    """One task (`id`, or `taskId` inline in a past revision). Due date: the task's `dueDate`,
    else its `stepDueDate`, else the step's (`step_due`); ACC sends no task `dueDate` (A6)."""
    party = _party(t.get("assignedTo"), t.get("assignedToType"))
    if party is None:
        return None
    due = next((v for v in (t.get("dueDate"), t.get("stepDueDate"), step_due) if _filled(v)),
               None)
    return ReviewTask(
        source_id=str(t.get("id") or t.get("taskId") or ""), party=party,
        status=_status_of(t), required=_bool(t.get("isRequired")),
        response_key=_str(t.get("responseId")),
        response_comment=_str(t.get("responseComment")), started_at=_dt(t.get("startedAt")),
        responded_at=_dt(t.get("respondedAt")), completed_at=_dt(t.get("completedAt")),
        due_date=_date(due))


def step_from_acc(s: dict, tasks: list[dict]) -> ReviewStep:
    """One step (`id`, or `stepId` inline in a past revision) with its tasks."""
    return ReviewStep(
        source_id=str(s.get("id") or s.get("stepId") or ""),
        number=_int(s.get("stepNumber")) or 0,
        status=_status_of(s), started_at=_dt(s.get("startedAt")),
        completed_at=_dt(s.get("completedAt")), due_date=_date(s.get("dueDate")),
        tasks=tuple(t for t in (task_from_acc(x, s.get("dueDate")) for x in tasks
                                if isinstance(x, dict)) if t is not None))


def linked_parties(payload: dict, user_id: str) -> set[tuple[str, str]]:
    """Company / role ids the payload links to `user_id` (assumption A13): a task assigned to
    a company / role that the user responded to, completed or started, or a party object that
    carries both the user's id and a `companyId`. Never co-occurrence alone."""
    found: set[tuple[str, str]] = set()

    def tasks_of(obj: dict):
        for t in obj.get("tasks") or []:
            if isinstance(t, dict):
                yield t
        for s in obj.get("steps") or []:
            if isinstance(s, dict):
                yield from tasks_of(s)

    for t in tasks_of(payload or {}):
        party = _party(t.get("assignedTo"), t.get("assignedToType"))
        if party is None or party.kind == "user":
            continue
        if user_id in (t.get("respondedBy"), t.get("completedBy"), t.get("startedBy")):
            found.add((party.kind, party.source_id))

    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("id") == user_id and _str(obj.get("companyId")):
                found.add(("company", str(obj["companyId"])))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(payload or {})
    return found


def package_labels(rows: list[dict]) -> dict[str, str]:
    """Package id -> shown name (check C2: 25 of UCSF's 275 package titles are shared). The
    title (else the number); a title several packages share gets the package number
    ("Door Hardware (12)"); if that still clashes, a running count ("(2)")."""
    base: dict[str, tuple[str, str | None]] = {}
    for r in rows or []:
        pid = _str(r.get("id"))
        if pid is None:
            continue
        ident = _str(r.get("identifier"))
        base[pid] = (_str(r.get("title")) or ident or "", ident)
    folds = Counter(title.casefold() for title, _ in base.values())
    out: dict[str, str] = {}
    taken: set[str] = set()
    for pid in sorted(base, key=lambda k: (base[k][1] or "", k)):
        title, ident = base[pid]
        label = title
        if title and folds[title.casefold()] > 1 and ident and ident != title:
            label = f"{title} ({ident})"
        n = 1
        while label and label.casefold() in taken:
            n += 1
            label = f"{title} ({n})"
        if label:
            taken.add(label.casefold())
        out[pid] = label
    return out


def parse_upload_urn(urn: str | None) -> tuple[str, str]:
    """`urn:adsk.objects:os.object:<bucket>/<key>` -> (bucket, key)."""
    if not urn or not urn.startswith(STORAGE_URN_PREFIX) or "/" not in urn:
        raise SourceError("failed", body="attachment has no storage urn")
    bucket, key = urn[len(STORAGE_URN_PREFIX):].split("/", 1)
    if not bucket or not key:
        raise SourceError("failed", body="attachment has no storage urn")
    return bucket, key


def check_signed_url(url: str) -> str:
    """A signed download URL must be https on an OSS / S3 host (assumption A10); the error
    keeps only the host (the URL is a credential)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise SourceError("failed", body="signed url unparseable") from None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(SIGNED_URL_HOST_SUFFIXES):
        raise SourceError("failed", body=f"signed url on an unexpected host: {host or '-'}")
    return url


# ------------------------------------------------------------ the adapter

class AccSubmittalSource:
    """`SubmittalSource` over one project's AccClient. Thread-safe for the crawl workers."""

    name = NAME

    def __init__(self, client: AccClient, *, bucket: RateBucket | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.client = client
        self.bucket = bucket if bucket is not None else SUBMITTALS_BUCKET
        self.sleep = sleep
        self._lock = threading.Lock()
        self.calls = 0  # every ACC call made through this adapter (the sync's call budget)
        self.count_mismatches: Counter[str] = Counter()  # paged reads whose total disagreed
        self._account: SourceAccount | None = None
        self._lookups: SubmittalLookups | None = None
        self._role_names: dict[str, str] = {}
        self._sort: str | None = LIST_SORT

    # -------------------------------------------------------- transport

    def _count(self) -> None:
        self.bucket.take()
        with self._lock:
            self.calls += 1

    @staticmethod
    def _error(e: AccError, missing: str) -> SourceError:
        status = e.status
        if status == 404:
            code = missing
        elif status == 403:
            code = "forbidden"
        elif status == 429:
            code = "rate_limited"
        else:
            code = "failed"
        return SourceError(code, status=status or None, body=e.body or "")

    def _get(self, path: str, params: dict | None = None, *,
             missing: str = "not_found") -> dict:
        """One Submittals GET; an ACC error -> SourceError (404 -> `missing`)."""
        self._count()
        try:
            return self.client.submittals_get(path, params)
        except AccError as e:
            raise self._error(e, missing) from None

    def _paged(self, path: str, params: dict | None = None, *,
               missing: str = "not_found", strict: bool = True) -> list[dict]:
        """Every row of a Submittals list (limit 50, verified against its total). A mismatch
        is counted in `count_mismatches` and logged; `strict` (every per-item read: revisions,
        steps, tasks, attachments) then raises `SourceError("failed",
        reason="incomplete_read")`, so a partial read is never stored as a complete one (the
        item keeps its stored detail / files and stays due); not strict (the lookup lists)
        returns the rows read."""
        def fetch(offset: int):
            page = self._get(path, {**(params or {}), "limit": PAGE_LIMIT, "offset": offset},
                             missing=missing)
            total = (page.get("pagination") or {}).get("totalResults")
            return ([r for r in page.get("results") or [] if isinstance(r, dict)],
                    int(total) if total is not None else None)
        rows, ok = page_verified(fetch, page_size=PAGE_LIMIT)
        if not ok:
            what = path.split("/")[-1] or path
            with self._lock:
                self.count_mismatches[what] += 1
            logger.warning("submittals: %s read count differs from ACC's total", what)
            if strict:
                raise SourceError("failed", reason=INCOMPLETE_READ)
        return rows

    def _project_path(self) -> str:
        return f"construction/admin/v1/projects/{self.client._platform_id()}"

    def _admin_get(self, suffix: str, params: dict | None = None) -> dict:
        """One ACC Admin GET (not a Submittals endpoint: RATE_PAUSE)."""
        self._count()
        return self.client.request("GET", f"{self._project_path()}/{suffix}", params=params)

    # -------------------------------------------------------- conversions

    def _record(self, payload: dict) -> SubmittalRecord:
        lk = self._lookups
        words = None
        if lk is not None and lk.state_labels:
            inverse = {neutral: acc for acc, neutral in STATE_MAP.items()}
            words = {**ACC_STATE_WORDS,
                     **{inverse[n]: w for n, w in lk.state_labels.items() if n in inverse}}
        return record_from_acc(payload, state_words=words,
                               specs=lk.specs if lk else None)

    # -------------------------------------------------------- SubmittalSource

    def list_items(self, *, updated_from: date | None, offset: int,
                   state: str | tuple[str, ...] | None = None) -> ItemPage:
        """One page of the items list, sorted by id (`LIST_SORT`, check 6). `state` (a
        neutral state, or a tuple of them) lists only those states' items (`filter[stateId]`,
        a tuple comma-separated: proved live 2026-12-09, see `sync_submittals` S1; `void`
        lists the void items the plain list leaves out, S2)."""
        params: dict = {"limit": PAGE_LIMIT, "offset": int(offset)}
        if updated_from is not None:
            today = self.client.now().astimezone(timezone.utc).date()
            params["filter[updatedAt]"] = f"{updated_from.isoformat()}..{today.isoformat()}"
        if state is not None:
            wanted = (state,) if isinstance(state, str) else tuple(state)
            acc_states = [ACC_STATE_OF.get(s) for s in wanted]
            if not wanted or None in acc_states:
                raise SourceError("failed", body=f"no source state for {state!r}")
            params["filter[stateId]"] = ",".join(acc_states)
        sort = self._sort
        if sort:
            params["sort"] = sort
        try:
            page = self._get("items", params, missing="not_supported")
        except SourceError as e:
            if not sort or e.status != 400:
                raise
            logger.warning("submittals: items sort %r refused (400); listing unsorted", sort)
            with self._lock:
                self._sort = None
            params = {k: v for k, v in params.items() if k != "sort"}
            page = self._get("items", params, missing="not_supported")
        rows = [r for r in page.get("results") or [] if isinstance(r, dict)]
        total = (page.get("pagination") or {}).get("totalResults")
        total = int(total) if total is not None else None
        nxt = int(offset) + len(rows)
        more = bool(rows) and (nxt < total if total is not None else len(rows) >= PAGE_LIMIT)
        return ItemPage(items=tuple(self._record(r) for r in rows), total=total,
                        next_offset=nxt if more else None)

    def item(self, source_id: str) -> SubmittalRecord | None:
        try:
            payload = self._get(f"items/{_seg(source_id)}")
        except SourceError as e:
            if e.code == "not_found":
                return None
            raise
        return self._record(payload)

    def _steps(self, source_id: str, rows: list[dict]) -> tuple[ReviewStep, ...]:
        steps = []
        for s in rows:
            if "tasks" in s:
                tasks = [t for t in s.get("tasks") or [] if isinstance(t, dict)]
            else:
                tasks = self._paged(f"items/{_seg(source_id)}/steps/{_seg(s.get('id'))}/tasks")
            steps.append(step_from_acc(s, tasks))
        return tuple(sorted(steps, key=lambda s: s.number))

    def revisions(self, source_id: str, *, known: tuple[Revision, ...] = (),
                  current: dict | None = None) -> tuple[Revision, ...]:
        """Every revision with its steps and tasks (A7, check 9): the past ones from
        `items/{id}/revisions` (steps and tasks inline; a past revision without inline steps
        falls back to `known`, else no steps, logged), the current one from the item (its
        `revision`, dates, response and manager) and `items/{id}/steps`. `current`: the
        stored record (`record_json` shape) of the item; when it is missing or behind the
        revisions list the item is read by id (one more call). 2 calls per item otherwise."""
        base = f"items/{_seg(source_id)}"
        past: dict[int, dict] = {}
        for r in self._paged(f"{base}/revisions"):
            n = _int(r.get("revision"))
            if n is not None:
                past[n] = r
        cur = _current_fields(current)
        after_past = max(past) + 1 if past else 0
        if cur is None or cur["number"] < after_past:
            rec = self.item(source_id)
            if rec is None:
                raise SourceError("not_found", status=404, body="item gone")
            cur = {"number": rec.revision, "received": rec.received_from_submitter,
                   "returned": rec.returned_at, "response": rec.response_key,
                   "manager": rec.manager}
            if cur["number"] in past:  # the list holds the current one too: it wins
                past.pop(cur["number"])
                after_past = max(past) + 1 if past else 0
        number = cur["number"] if cur["number"] is not None else after_past
        if number < after_past:  # the item's revision is behind its own past ones
            logger.warning("submittals: item revision behind its revisions list; using %d",
                           after_past)
            number = after_past
        known_by = {r.number: r for r in known or ()}
        out = []
        for n in sorted(past):
            r = past[n]
            if isinstance(r.get("steps"), list):
                steps = self._steps(source_id, [s for s in r["steps"] if isinstance(s, dict)])
            elif n in known_by:
                steps = known_by[n].steps
            else:
                logger.warning("submittals: a past revision came without its steps")
                steps = ()
            out.append(Revision(
                number=n, steps=steps,
                received_from_submitter=_dt(r.get("receivedFromSubmitter")),
                returned_at=_dt(r.get("receivedFromReview")),
                response_key=_str(r.get("responseId")),
                manager=_party(r.get("manager"), r.get("managerType"))))
        out.append(Revision(
            number=number, steps=self._steps(source_id, self._paged(f"{base}/steps")),
            received_from_submitter=cur["received"], returned_at=cur["returned"],
            response_key=cur["response"], manager=cur["manager"]))
        return tuple(out)

    def _attachment_rows(self, source_id: str) -> list[dict]:
        return self._paged(f"items/{_seg(source_id)}/attachments")

    def files(self, source_id: str) -> tuple[SubmittalFile, ...]:
        out = []
        for a in self._attachment_rows(source_id):
            ref = _str(a.get("id"))
            if ref is None:
                continue
            out.append(SubmittalFile(
                ref=ref, name=_str(a.get("name")) or "",
                category=FILE_CATEGORY.get(str(a.get("categoryId") or "").strip(), "other"),
                revision=_int(a.get("revision")), uploaded=_bool(a.get("isFileUploaded")),
                review_task=bool(_str(a.get("taskId"))), modified=_dt(a.get("updatedAt"))))
        return tuple(out)

    def lookups(self) -> SubmittalLookups:
        responses = tuple(
            ResponseOption(
                key=str(r["id"]), label=_str(r.get("value")) or "",
                category=RESPONSE_CATEGORY.get(str(r.get("categoryId") or "").strip(),
                                               "unmapped"),
                active=r.get("isActive") is not False)
            for r in self._paged("responses", missing="not_supported", strict=False) if r.get("id"))
        types = {str(r["id"]): _str(r.get("value")) or "" for r in self._paged("item-types", strict=False)
                 if r.get("id")}
        specs = {}
        for r in self._paged("specs", strict=False):
            if r.get("id"):
                ident, title = _str(r.get("identifier")), _str(r.get("title"))
                specs[str(r["id"])] = " - ".join(x for x in (ident, title) if x)
        packages = package_labels(self._paged("packages", strict=False))
        state_labels = dict(_state_words(self._get("metadata")))
        party_names: dict[str, str] = {f"role:{k}": v for k, v in self._role_names.items()}
        try:
            for c in self._admin_paged("companies"):
                if c.get("id") and _str(c.get("name")):
                    party_names[f"company:{c['id']}"] = str(c["name"]).strip()
        except AccError as e:
            logger.info("submittals: admin companies read refused (%s); names from payloads",
                        e.status)
        lk = SubmittalLookups(responses=responses, types=types, specs=specs,
                              packages=packages, state_labels=state_labels,
                              party_names=party_names)
        self._lookups = lk
        return lk

    def _admin_paged(self, suffix: str) -> list[dict]:
        out: list[dict] = []
        offset = 0
        for _ in range(100):
            page = self._admin_get(suffix, {"limit": ADMIN_PAGE_LIMIT, "offset": offset})
            rows = [r for r in page.get("results") or [] if isinstance(r, dict)]
            out.extend(rows)
            total = (page.get("pagination") or {}).get("totalResults")
            offset += len(rows)
            if not rows or total is None or offset >= int(total):
                break
        return out

    def _check_identity(self, user_id: str) -> None:
        """Assumption A4: the Submittals user id is the stored ACC identity's id."""
        ident = self.client.store.get_acc_identity(self.client.project_id) or {}
        stored = ident.get("user_id")
        if stored and stored != user_id:
            raise SourceError("failed", body="submittals users/me differs from the identity",
                              reason="identity_mismatch")

    def account(self, *, refresh: bool = True) -> SourceAccount:
        """The connected account's parties: its user id, plus its company / role ids from
        (1) Submittals users/me, (2) the ACC Admin project user (403 = a note, never an error),
        (3) payload links on the first listed page (`linked_parties`). `refresh=False` returns
        the cached answer when there is one."""
        if not refresh and self._account is not None:
            return self._account
        me = self._get("users/me", missing="not_supported")
        user_id = _str(me.get("id")) or _str((me.get("user") or {}).get("id"))
        if user_id is None:
            raise SourceError("failed", body="users/me returned no user id")
        self._check_identity(user_id)
        parties: set[tuple[str, str]] = {("user", user_id)}
        notes: list[str] = []
        company = _str(me.get("companyId"))
        for rid in _ids(me.get("roleIds")):
            parties.add(("role", rid))
        try:
            admin = self._admin_get(f"users/{_seg(user_id)}")
            company = company or _str(admin.get("companyId"))
            for rid in _ids(admin.get("roleIds")):
                parties.add(("role", rid))
            for role in admin.get("roles") or []:
                if isinstance(role, dict) and _str(role.get("id")):
                    parties.add(("role", str(role["id"])))
                    if _str(role.get("name")):
                        self._role_names[str(role["id"])] = str(role["name"]).strip()
        except AccError as e:
            notes.append("admin_users_forbidden" if e.status == 403 else "admin_users_failed")
        if company is None:
            page = self.list_items(updated_from=None, offset=0)
            for rec in page.items:
                for kind, sid in linked_parties(rec.raw, user_id):
                    parties.add((kind, sid))
            company = next((sid for kind, sid in parties if kind == "company"), None)
        if company is not None:
            parties.add(("company", company))
        else:
            notes.append("nya_company_unknown")
        acct = SourceAccount(user_id=user_id, parties=frozenset(parties),
                             company_role_known=company is not None, notes=tuple(notes))
        self._account = acct
        return acct

    def download_url(self, source_id: str, ref: str) -> tuple[str, str]:
        """(one-use signed URL, file name) of one attachment, resolved against a fresh
        attachment list. The URL is never logged, audited or sent to a client."""
        row = next((a for a in self._attachment_rows(source_id)
                    if str(a.get("id") or "") == str(ref)), None)
        if row is None:
            raise SourceError("not_found", status=404, body="attachment not listed")
        bucket, key = parse_upload_urn(_str(row.get("uploadUrn")))
        self._count()
        try:
            url = self.client.oss_signed_download(bucket, key)
        except AccError as e:
            raise self._error(e, "not_found") from None
        try:
            check_signed_url(url)
        except SourceError:
            logger.warning("submittals: signed url refused (host %s)",
                           urlsplit(redact_url(url)).hostname or "-")
            raise
        return url, safe_filename(_str(row.get("name")))

    def crawl_workers(self, now: datetime) -> int:
        return crawl_workers(now)

    def with_lookups(self, lookups: SubmittalLookups) -> "AccSubmittalSource":
        """Use already stored lookups for name resolution (no ACC call)."""
        self._lookups = lookups
        return self


def _seg(value) -> str:
    return quote(str(value or ""), safe="")


def _current_fields(data: dict | None) -> dict | None:
    """The current revision's fields from a stored record (`record_json` keys); None without
    a record or a revision number."""
    if not data or _int(data.get("revision")) is None:
        return None
    m = data.get("manager") if isinstance(data.get("manager"), dict) else {}
    kind, pid = m.get("kind"), _str(m.get("id"))
    return {"number": _int(data.get("revision")),
            "received": _dt(data.get("receivedFromSubmitter")),
            "returned": _dt(data.get("returnedAt")), "response": _str(data.get("response")),
            "manager": Party(kind, pid, m.get("name")) if kind in ("user", "company", "role")
            and pid else None}


def _state_words(meta: dict):
    """ACC state words from `GET metadata`, keyed by neutral state (when it lists them)."""
    for key in ("states", "itemStates"):
        for s in meta.get(key) or []:
            if isinstance(s, dict):
                acc_id = _str(s.get("id"))
                word = _str(s.get("value")) or _str(s.get("name"))
                if acc_id in STATE_MAP and word:
                    yield STATE_MAP[acc_id], word


__all__ = ["AccSubmittalSource", "RateBucket", "SUBMITTALS_BUCKET", "set_process_rate",
           "crawl_workers", "record_from_acc", "MAPPED_KEYS", "MAPPED_EXTRA_KEYS",
           "UNMAPPED_KEYS", "linked_parties"]
