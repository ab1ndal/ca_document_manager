"""The neutral submittal source boundary (submittals plan, Task 5).

Every source (ACC first, later Procore, Excel logs, email) returns these dataclasses; the
shared code (sync, store, views) reads only them and the stored JSON written by `record_json`,
`revisions_json` and `parties_json` (the only translation to JSON). Source ids are opaque
strings; a source's own enum values (ACC `stateId`, `statusId`, `categoryId`) never leave its
adapter, except inside the raw payload (`data.source.raw`).

Party kinds: `user`, `company`, `role`. Neutral states: `submittal_rules.STATES`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

PartyKind = Literal["user", "company", "role"]
TaskStatus = Literal["not_started", "in_progress", "completed", "unknown"]
ResponseCategory = Literal["approved", "approved_as_noted", "revise_resubmit", "rejected",
                           "for_record", "unmapped"]
FILE_CATEGORIES = ("submission", "for_review", "review_response", "final_response",
                   "previous_submission", "previous_for_review", "previous_review_response",
                   "previous_final_response", "other")
SOURCE_ERROR_CODES = frozenset({"not_supported", "forbidden", "not_found", "rate_limited",
                                "failed"})
# Raw payload keys never stored (per-user permission flags, not item data).
RAW_STRIPPED_KEYS = ("permittedActions",)
# `record_json` keys without a catalog field (every other key has one, Task 6).
RECORD_ONLY_KEYS: dict[str, str] = {
    "id": "item id, never shown",
    "source": "adapter name + raw payload",
    "numberSort": "sort helper of number",
}


@dataclass(frozen=True)
class Party:
    kind: PartyKind
    source_id: str
    name: str | None = None


@dataclass(frozen=True)
class ReviewTask:
    source_id: str
    party: Party
    status: TaskStatus
    required: bool
    response_key: str | None
    response_comment: str | None
    started_at: datetime | None
    responded_at: datetime | None
    completed_at: datetime | None
    due_date: date | None


@dataclass(frozen=True)
class ReviewStep:
    source_id: str
    number: int
    status: TaskStatus
    started_at: datetime | None
    completed_at: datetime | None
    due_date: date | None
    tasks: tuple[ReviewTask, ...] = ()


@dataclass(frozen=True)
class Revision:
    number: int
    steps: tuple[ReviewStep, ...]
    received_from_submitter: datetime | None
    returned_at: datetime | None
    response_key: str | None
    manager: Party | None


Scalar = str | int | float | bool | date | datetime | None


@dataclass(frozen=True)
class SubmittalRecord:
    source: str
    source_id: str
    number: str | None
    number_sort: str | None
    title: str | None
    description: str | None
    state: str
    status_label: str | None
    revision: int | None
    spec_section: str | None
    spec_title: str | None
    package: str | None  # the source's package key (named by `SubmittalLookups.packages`)
    type_key: str | None
    priority: str | None
    due_date: date | None
    required_on_site_date: date | None
    received_from_submitter: datetime | None
    updated_at: datetime | None
    ball_in_court: tuple[Party, ...]
    manager: Party | None
    subcontractor: Party | None
    watchers: tuple[Party, ...]
    response_key: str | None
    response_comment: str | None
    responded_at: datetime | None
    created_at: datetime | None
    published_at: datetime | None
    required_approval_date: date | None
    submitter_due_date: date | None
    manager_due_date: date | None
    lead_time_days: int | None
    sent_to_review_at: datetime | None
    returned_at: datetime | None
    extra: dict[str, Scalar] = field(default_factory=dict)
    unmapped_filled: tuple[str, ...] = ()
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SubmittalFile:
    ref: str
    name: str
    category: str  # one of FILE_CATEGORIES
    revision: int | None
    uploaded: bool
    review_task: bool
    modified: datetime | None


@dataclass(frozen=True)
class ResponseOption:
    key: str
    label: str
    category: ResponseCategory
    active: bool


@dataclass(frozen=True)
class SubmittalLookups:
    responses: tuple[ResponseOption, ...] = ()
    types: dict[str, str] = field(default_factory=dict)
    specs: dict[str, str] = field(default_factory=dict)
    packages: dict[str, str] = field(default_factory=dict)      # package key -> distinct name
    state_labels: dict[str, str] = field(default_factory=dict)  # neutral state -> source word
    party_names: dict[str, str] = field(default_factory=dict)   # "kind:id" -> name


@dataclass(frozen=True)
class SourceAccount:
    user_id: str
    parties: frozenset[tuple[str, str]]
    company_role_known: bool
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ItemPage:
    items: tuple[SubmittalRecord, ...]
    total: int | None
    next_offset: int | None


class SourceError(Exception):
    """A source read failed. `code` in SOURCE_ERROR_CODES; `status` the source's HTTP status
    (None = no answer); `body` the source's text (server-side only, never sent to a client);
    `reason` an optional finer code for the sync (e.g. `identity_mismatch`)."""

    def __init__(self, code: str, *, status: int | None = None, body: str = "",
                 reason: str | None = None):
        if code not in SOURCE_ERROR_CODES:
            raise ValueError(f"unknown source error code: {code!r}")
        super().__init__(f"source error {code}" + (f" ({reason})" if reason else "")
                         + (f" status {status}" if status is not None else ""))
        self.code = code
        self.status = status
        self.body = body
        self.reason = reason


@runtime_checkable
class SubmittalSource(Protocol):
    """`list_items(state=...)`: only the items in that neutral state, or in any of a tuple of
    them (`void` lists the void items a plain list leaves out). `revisions(current=...)`: the stored record JSON of the
    item (its current revision's number, dates, response and manager), so a source that lists
    only past revisions needs no extra read."""

    name: str

    def list_items(self, *, updated_from: date | None, offset: int,
                   state: str | tuple[str, ...] | None = None) -> ItemPage: ...

    def item(self, source_id: str) -> SubmittalRecord | None: ...

    def revisions(self, source_id: str, *, known: tuple[Revision, ...] = (),
                  current: dict | None = None) -> tuple[Revision, ...]: ...

    def files(self, source_id: str) -> tuple[SubmittalFile, ...]: ...

    def lookups(self) -> SubmittalLookups: ...

    def account(self, *, refresh: bool = True) -> SourceAccount: ...

    def download_url(self, source_id: str, ref: str) -> tuple[str, str]: ...

    def crawl_workers(self, now: datetime) -> int: ...


# ---------------------------------------------------------------- stored JSON (the only translation)

def _iso(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _party(p: Party | None) -> dict | None:
    if p is None:
        return None
    return {"kind": p.kind, "id": p.source_id, "name": p.name}


def strip_raw(raw: dict) -> dict:
    """The raw payload as stored: per-user keys (RAW_STRIPPED_KEYS) removed."""
    return {k: v for k, v in (raw or {}).items() if k not in RAW_STRIPPED_KEYS}


def record_json(r: SubmittalRecord) -> dict:
    """The stored record (`submittals.data`): every neutral field under its catalog key, the
    item id at `id`, the number at `number`, the source name and its raw payload under
    `source`. `extra` keys are flattened as they are."""
    data = {
        "id": r.source_id,
        "number": r.number,
        "numberSort": r.number_sort,
        "title": r.title,
        "description": r.description,
        "state": r.state,
        "statusLabel": r.status_label,
        "revision": r.revision,
        "specSection": r.spec_section,
        "specTitle": r.spec_title,
        "package": r.package,
        "type": r.type_key,
        "priority": r.priority,
        "dueDate": _iso(r.due_date),
        "requiredOnSiteDate": _iso(r.required_on_site_date),
        "requiredApprovalDate": _iso(r.required_approval_date),
        "submitterDueDate": _iso(r.submitter_due_date),
        "managerDueDate": _iso(r.manager_due_date),
        "leadTimeDays": r.lead_time_days,
        "receivedFromSubmitter": _iso(r.received_from_submitter),
        "sentToReviewAt": _iso(r.sent_to_review_at),
        "returnedAt": _iso(r.returned_at),
        "respondedAt": _iso(r.responded_at),
        "createdAt": _iso(r.created_at),
        "publishedAt": _iso(r.published_at),
        "updatedAt": _iso(r.updated_at),
        "ballInCourt": [_party(p) for p in r.ball_in_court],
        "manager": _party(r.manager),
        "subcontractor": _party(r.subcontractor),
        "watchers": [_party(p) for p in r.watchers],
        "response": r.response_key,
        "responseComment": r.response_comment,
    }
    for key, value in r.extra.items():
        if key in data or key in RECORD_ONLY_KEYS:
            raise ValueError(f"extra key {key!r} clashes with a record key")
        data[key] = _iso(value)
    data["source"] = {"name": r.source, "raw": strip_raw(r.raw)}
    return data


def revisions_json(revs) -> list[dict]:
    """The stored revisions (`submittal_derived.revisions`), oldest first, in the shape
    `submittal_rules` reads. Source ids are kept (`id`) for the adapter's reuse of past
    revisions; the view path never sends them to a client."""
    out = []
    for rev in sorted(revs, key=lambda r: r.number):
        out.append({
            "number": rev.number,
            "receivedFromSubmitter": _iso(rev.received_from_submitter),
            "returnedAt": _iso(rev.returned_at),
            "response": rev.response_key,
            "manager": _party(rev.manager),
            "steps": [{
                "id": s.source_id,
                "number": s.number,
                "status": s.status,
                "startedAt": _iso(s.started_at),
                "completedAt": _iso(s.completed_at),
                "dueDate": _iso(s.due_date),
                "tasks": [{
                    "id": t.source_id,
                    "party": _party(t.party),
                    "status": t.status,
                    "required": t.required,
                    "response": t.response_key,
                    "responseComment": t.response_comment,
                    "startedAt": _iso(t.started_at),
                    "respondedAt": _iso(t.responded_at),
                    "completedAt": _iso(t.completed_at),
                    "dueDate": _iso(t.due_date),
                } for t in s.tasks],
            } for s in sorted(rev.steps, key=lambda s: s.number)],
        })
    return out


def _dt(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _d(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _party_from(d: dict | None) -> Party | None:
    if not d or not d.get("kind") or not d.get("id"):
        return None
    return Party(d["kind"], str(d["id"]), d.get("name"))


def revisions_from_json(stored: list[dict] | None) -> tuple[Revision, ...]:
    """The inverse of `revisions_json` (the `known=` revisions an adapter may reuse)."""
    out = []
    for rev in stored or []:
        steps = []
        for s in rev.get("steps") or []:
            tasks = []
            for t in s.get("tasks") or []:
                party = _party_from(t.get("party"))
                if party is None:
                    continue
                tasks.append(ReviewTask(
                    source_id=str(t.get("id") or ""), party=party,
                    status=t.get("status") or "unknown", required=bool(t.get("required")),
                    response_key=t.get("response"), response_comment=t.get("responseComment"),
                    started_at=_dt(t.get("startedAt")), responded_at=_dt(t.get("respondedAt")),
                    completed_at=_dt(t.get("completedAt")), due_date=_d(t.get("dueDate"))))
            steps.append(ReviewStep(
                source_id=str(s.get("id") or ""), number=int(s.get("number") or 0),
                status=s.get("status") or "unknown", started_at=_dt(s.get("startedAt")),
                completed_at=_dt(s.get("completedAt")), due_date=_d(s.get("dueDate")),
                tasks=tuple(tasks)))
        out.append(Revision(
            number=int(rev.get("number") or 0), steps=tuple(steps),
            received_from_submitter=_dt(rev.get("receivedFromSubmitter")),
            returned_at=_dt(rev.get("returnedAt")), response_key=rev.get("response"),
            manager=_party_from(rev.get("manager"))))
    return tuple(sorted(out, key=lambda r: r.number))


def _step_started(step: ReviewStep) -> bool:
    return step.started_at is not None or step.status in ("in_progress", "completed")


def parties_json(r: SubmittalRecord, revs) -> list[dict]:
    """Every party of the item in the stored shape (`submittal_derived.parties`): the list
    parties (ball in court, manager, subcontractor, watchers; current revision, `open` True)
    and one reviewer party per review task of every revision (`open` = task not completed,
    `started` = its step under way, `status`, `step`). Sorted by (role, kind, id, revision,
    step) so the stored JSON is stable."""
    out: list[dict] = []

    def add(role: str, p: Party | None, revision, is_open: bool, **more) -> None:
        if p is None or not p.source_id:
            return
        out.append({"role": role, "kind": p.kind, "id": p.source_id, "name": p.name,
                    "revision": revision, "open": is_open, **more})

    for p in r.ball_in_court:
        add("ball", p, r.revision, True)
    add("manager", r.manager, r.revision, True)
    add("subcontractor", r.subcontractor, r.revision, True)
    for p in r.watchers:
        add("watcher", p, r.revision, True)
    for rev in revs or ():
        for step in rev.steps:
            for t in step.tasks:
                add("reviewer", t.party, rev.number, t.status != "completed",
                    started=_step_started(step), status=t.status, step=step.number)

    def key(p: dict):
        rev = p.get("revision")
        return (p["role"], p["kind"], p["id"], -1 if rev is None else rev, p.get("step") or 0)
    return sorted(out, key=key)
