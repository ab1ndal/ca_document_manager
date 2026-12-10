"""The submittal sync (submittals plan, Task 6): list -> upsert -> by-id checks -> detail and
files crawls, under the project's submittal sync lock (class 4), plus the one-off detail
backfill, the uncapped first detail crawl and a store-only re-derivation. Also the CLI:

    python -m backend.sync_submittals --project <id> --mode incremental|full [--every SECONDS]
    python -m backend.sync_submittals --project <id> --backfill-detail [--batch 200]
                                      [--yield-seconds 90]

Reads the source only through the neutral `SubmittalSource` boundary; writes only submittal
tables, the submittal sync state and `sync_runs` rows of kind `submittal` (the RFI sync, its
lock and its state are never touched).

Status words are the RFI ones (`ok | warning | error | skipped | incomplete`): warning codes
(`search_count_mismatch`, `missing_unread:<n>`, `unknown_state:<label>`,
`unmapped_source_field:<key>`, `nya_company_unknown`, per-item detail / files failures below
the failing threshold, name notes) end `warning`, which counts as a success
(`last_success_at`); `submittals_unavailable`, `submittals_forbidden`, `detail_failing` and
raised exceptions end `error`.

Task 0 (live read-only probe of UCSF, 2026-12-07) answers, S1-S8:

- S1 holds (re-probed 2026-12-09, `scripts/probe_submittal_open_filter.py`): the first probe's
  1,331 "open items in the list" counted the unsorted list's repeated rows. With `sort=id asc`
  the comma list `filter[stateId]=sbc-1,mgr-1,rev,mgr-2` answered a total of 1,500 = the sum
  of the four single-state totals = the open items of the whole (2,966, no repeats) list, the
  same ids, only open states (`OPEN_STATE_FILTER_PROVED = True`): the background open pass
  lists only the open states (`_Run._open_pass_filtered`); the on-open pass still reads by id.
- S2 holds: `filter[stateId]=void` lists the void items (total 239), so full runs page it
  (`VOID_LIST_PROVED`, `_Run.void_list_step`) and read by id only stored items missing from
  both lists.
- S3 needs input: an unknown id answers 404; no private item was available (A12), so a None
  by id still deletes at once.
- S4 holds: 0/26 items had a response after their `updatedAt` (a response moves it);
  `files_sig` stays `revision|updatedAt`.
- S5 unclear: the `updatedAt` filter is honoured and times are UTC (`Z`); the one-day window
  matched 32 of 41 expected rows, so the window keeps its one UTC day of overlap.
- S6 measured: 3.0 calls per multi-revision item (2 detail + 1 files); a first crawl of
  UCSF's 2,969 items is ~8,907 calls (~45 min at 200/min). Caps below recomputed.
- S7 holds: no unknown state seen.
- S8 unknown: no ball-in-court company at UCSF (every party is a user).

Check 6: an unsorted items list repeats rows across pages (2,969 rows, 342 repeats). The
adapter sorts by id; the run also dedupes by id and, when the distinct ids fall short of the
total, lists again state by state (`_Run._recover_list`); still short = warning
`search_count_mismatch` and an incremental run keeps its watermark.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

from backend import (item_kinds, nya_parties, submittal_parties, submittal_revisions,
                     submittal_rules, sync_core)
from backend.errors import AccAuthExpired
from backend.sources.paging import page_verified
from backend.sources.submittals import (SourceError, SubmittalRecord, parties_json,
                                        record_json, revisions_from_json, revisions_json)
from backend.store import SubmittalDerivation, SubmittalUpsert, error_text
from backend.submittal_rules import NyaParties

logger = logging.getLogger(__name__)

KIND = item_kinds.SUBMITTAL
UTC = timezone.utc
PACIFIC = ZoneInfo("America/Los_Angeles")
MODES = ("incremental", "full")
PROFILES = ("background", "on_open", "manual")
PAGE_SIZE = 50  # the source's page limit (ACC: at most 50)
# List pages fetched at once after the first page gave the total (`page_verified(workers=)`;
# each call still takes an ACC_SEMAPHORE permit and the Submittals rate bucket, and waits out a
# 429 pause, in the client). 3 = the submittal crawls' night share of the 8 permits; the
# list never runs alongside this run's crawls. Measured on UCSF (2,966 items, 60 pages): 52 s
# one page at a time, 20 s with 3. Runs with a call budget (on open) page one at a time.
LIST_WORKERS = 3

# Caps per run, from the measured cost (check 9: a detail read = 2 calls, a files read = 1).
# The detail caps doubled for the same call budget as the 4-calls-per-item estimate: a full
# run's crawls stay under ~3,000 calls (~9 min at the server's 350/min), a background /
# manual run's under ~200. Never-read items beyond an incremental cap are left to
# `first_detail_crawl` / `--backfill-detail`.
SUBMITTAL_CAPS: dict[str, dict[str, int]] = {
    "full": {"detail": 1200, "files": 600, "slice": 40},
    "background": {"detail": 48, "files": 24, "slice": 40},
    "manual": {"detail": 48, "files": 24, "slice": 0},
    "on_open": {"detail": 24, "files": 24, "slice": 0},
}
# Source calls that fit ~10 s at the server rate (350/min = ~58 in 10 s), under
# REFRESH_MAX_WAIT = 12 s: unchanged by check 9 (about 25 detail reads or 50 by-id reads).
ON_OPEN_CALL_BUDGET = 50
# On-open open pass: at most this many by-id reads of items stored open with NYA (group 1/2).
ON_OPEN_OPEN_PAGES = 20
BY_ID_CAP = 100
INACCESSIBLE_RETRY_EVERY = timedelta(hours=6)
CRAWL_CHUNK = 16  # reads between two fence checks / heartbeats
DETAIL_FAIL_PROBE = 16  # the run fails fast when >= 75% of the first 16 detail reads fail
DETAIL_FAIL_FRACTION = 0.75
DETAIL_FAIL_MIN = 4  # ... and at least this many were tried
BATCH_FAIL_MIN = 4  # a backfill batch fails when more than half (>= this many) fail

# Task 0 check 2 (see the module docstring): S1 holds (re-probed 2026-12-09), S2 holds.
OPEN_STATE_FILTER_PROVED = True
# The background open pass lists these states only (`_Run._open_pass_filtered`).
OPEN_PASS_STATES = ("awaiting_submission", "submitted", "in_review", "reviewed")
# ... and reads by id the stored open items that list omits (closed, voided, deleted or private
# since, without a move of `updatedAt`); more than this: the whole list instead.
OPEN_MISSING_BY_ID_CAP = 50
VOID_LIST_PROVED = True
# The recovery listing of a short list (`_Run._recover_list`): every state a plain list holds.
LIST_RECOVERY_STATES = ("draft", "awaiting_submission", "submitted", "in_review", "reviewed",
                        "closed")

# backfill / first crawl
BACKFILL_BATCH = 200
BACKFILL_YIELD_SECONDS = 90.0
BACKFILL_LOCK_WAIT_SECONDS = 1800.0
BACKFILL_LOCK_RETRY_SECONDS = 2.0
FIRST_CRAWL_BATCH = 25
FIRST_CRAWL_YIELD_SECONDS = 3.0
FIRST_CRAWL_LOCK_WAIT_SECONDS = 60.0

# error codes (run results)
SUBMITTALS_UNAVAILABLE = "submittals_unavailable"
SUBMITTALS_FORBIDDEN = "submittals_forbidden"
DETAIL_FAILING = "detail_failing"
SEARCH_COUNT_MISMATCH = "search_count_mismatch"
VOID_COUNT_MISMATCH = "void_count_mismatch"
OPEN_PASS_RATE_LIMITED = "open_pass_rate_limited"  # the on-open by-id pass hit ACC's 429
LOOKUPS_INCOMPLETE = "lookups_incomplete"  # a lookup list read short of its total
LIST_HEARTBEAT_PAGES = 10  # list pages between two run heartbeats
FULL_SYNC_REQUIRED = "full_sync_required"
PLATFORM_PICK_CHANGED = "platform_project_changed"
NYA_COMPANY_UNKNOWN = "nya_company_unknown"
# Account notes that are expected and never a warning (A11: a consultant account cannot read
# ACC Admin); counted on the run.
EXPECTED_ACCOUNT_NOTES = frozenset({"admin_users_forbidden"})

# On-open open pass: where each project's rotation stopped (in-process; a restart starts over)
_ON_OPEN_CURSOR: dict[str, str] = {}
_ON_OPEN_MU = threading.Lock()

_EMPTY_RECORD = SubmittalRecord(
    source="", source_id="", number=None, number_sort=None, title=None, description=None,
    state="unknown", status_label=None, revision=None, spec_section=None, spec_title=None,
    package=None, type_key=None, priority=None, due_date=None, required_on_site_date=None,
    received_from_submitter=None, updated_at=None, ball_in_court=(), manager=None,
    subcontractor=None, watchers=(), response_key=None, response_comment=None,
    responded_at=None, created_at=None, published_at=None, required_approval_date=None,
    submitter_due_date=None, manager_due_date=None, lead_time_days=None,
    sent_to_review_at=None, returned_at=None)


class _BudgetStop(Exception):
    """The on-open call budget is spent: the rest is left to the next background run."""


class _DetailFailing(Exception):
    """Most detail reads fail: the run ends `error` / `detail_failing`."""


def _clock(now) -> Callable[[], datetime]:
    return now if callable(now) else (lambda: now)


def pacific_date(at: datetime) -> date:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(PACIFIC).date()


def _source_error_code(e: SourceError) -> str:
    if e.code == "not_supported":
        return SUBMITTALS_UNAVAILABLE
    if e.code == "forbidden":
        return SUBMITTALS_FORBIDDEN
    return e.reason or f"source_{e.code}"


def _calls(source) -> int:
    return int(getattr(source, "calls", 0) or 0)


def _credentials_version(store, project_id: str):
    return (store.get_acc_identity(project_id) or {}).get("version")


# ---------------------------------------------------------------- derivation (pure + stored)

def _party_key(p: dict):
    rev = p.get("revision")
    return (p["role"], p["kind"], p["id"], -1 if rev is None else rev, p.get("step") or 0)


def reviewer_parties(revisions) -> list[dict]:
    """The reviewer parties of source revisions (stored party shape)."""
    return parties_json(_EMPTY_RECORD, revisions)


def merged_parties(list_parties: Iterable[dict], revisions_stored: list[dict] | None,
                   stored_parties: Iterable[dict] = ()) -> list[dict]:
    """List parties (every role but `reviewer`) + reviewer parties from the stored revisions
    (none stored yet: the reviewer parties already stored), sorted as `parties_json`."""
    out = [dict(p) for p in list_parties if p.get("role") != "reviewer"]
    if revisions_stored is not None:
        out += reviewer_parties(revisions_from_json(revisions_stored))
    else:
        out += [dict(p) for p in stored_parties if p.get("role") == "reviewer"]
    return sorted(out, key=_party_key)


@dataclass(frozen=True)
class NyaContext:
    """NYA's parties for one run / re-derivation: `nya` = account ∪ setup."""
    nya: NyaParties
    account: NyaParties
    setup: NyaParties
    scope_pred: Callable[[dict], bool]

    def seen_by(self, parties: Iterable[dict]) -> list[str]:
        return submittal_parties.seen_by_keys(
            parties, self.account, self.setup,
            lambda p: submittal_rules.took_part([p], self.nya))


def all_in_scope(_data: dict) -> bool:
    """The default submittal scope (no `scope:submittal` saved): every item."""
    return True


def scope_predicate(store, project_id: str) -> Callable[[dict], bool]:
    """The project's submittal scope (`scope:submittal`, Task 8:
    `conditions.project.scope_predicate(kind="submittal")`) as a predicate over the stored
    record JSON; a scope that can't be used keeps the stored flags (logged)."""
    from backend.conditions import project as cproject

    return cproject.submittal_scope_fn(store, project_id)[0]


def _manager_received(revisions_stored: list[dict] | None, record_data: dict,
                      revision: int | None, nya: NyaParties) -> datetime | None:
    """The source's received-from-submitter time when NYA is the item's manager (current
    revision's manager when stored, else the record's)."""
    rev = None
    if revisions_stored:
        rev = next((r for r in revisions_stored if r.get("number") == revision), None) \
            or max(revisions_stored, key=lambda r: r.get("number") or 0)
    manager = (rev or {}).get("manager") or record_data.get("manager")
    when = (rev or {}).get("receivedFromSubmitter") or record_data.get("receivedFromSubmitter")
    if not manager or not submittal_rules.matches(manager, nya) or not when:
        return None
    return submittal_rules._ts(when)


def derive(state: str, revision: int | None, parties: list[dict],
           revisions_stored: list[dict] | None, record_data: dict, ctx: NyaContext, *,
           inaccessible: bool, marked: bool) -> dict:
    """Every derived value of one item from its parties and stored revisions: `took_part`,
    `seen_by`, `view_group` and Received / Responded by NYA (only for a marked item: never
    stored for unmarked ones)."""
    took = submittal_rules.took_part(parties, ctx.nya)
    with_nya = submittal_rules.with_nya_now(state, parties, revision, ctx.nya)
    group = submittal_rules.view_group(state, with_nya, inaccessible=inaccessible)
    received = responded = None
    if took or marked:
        received, responded = submittal_rules.received_responded(
            revisions_stored or [], revision, ctx.nya,
            manager_received=_manager_received(revisions_stored, record_data, revision,
                                               ctx.nya))
    return {"took_part": took, "seen_by": ctx.seen_by(parties), "view_group": group,
            "received_at": received, "responded_at": responded}


BAD_SOURCE_ID = "bad_source_id"


def revision_rows(state: str, revision: int | None, parties: list[dict],
                  revisions_stored: list[dict] | None, record_data: dict, ctx: NyaContext, *,
                  stored_rows: dict | None, inaccessible: bool, has_detail: bool,
                  now: datetime, removed: Iterable[str] = frozenset()
                  ) -> tuple[tuple, list[str]]:
    """The item's revision rows (`submittal_revisions.derive_revisions`) and run warnings.
    `stored_rows`: the item's entry of `Store.submittal_revision_marks` (plans only)."""
    rows, warnings = submittal_revisions.derive_revisions(
        state=state, item_revision=revision, parties=parties,
        revisions_stored=revisions_stored, record_data=record_data,
        stored_rows=stored_rows or {}, ctx=ctx, inaccessible=inaccessible,
        has_detail=has_detail, now=now, removed_setup_keys=removed)
    return tuple(rows), warnings


def _inaccessible_rows(item, derived: dict, ctx: NyaContext, stored_rows: dict | None,
                       now: datetime) -> tuple[tuple, list[str]]:
    """Revision rows of a stored item the source now refuses (403): every group None."""
    if item is None:
        return (), []
    parties = merged_parties(derived.get("parties") or [], derived.get("revisions"),
                             derived.get("parties") or [])
    return revision_rows(item.state, item.revision, parties, derived.get("revisions"),
                         item.data, ctx, stored_rows=stored_rows, inaccessible=True,
                         has_detail=bool(item.has_detail), now=now)


def files_json(files) -> list[dict]:
    """Stored `submittal_derived.files` (neutral shape; `ref` is the source's opaque file ref,
    used for downloads and never shown)."""
    out = []
    for f in files or ():
        out.append({"ref": f.ref, "name": f.name, "category": f.category,
                    "revision": f.revision, "uploaded": bool(f.uploaded),
                    "reviewTask": bool(f.review_task),
                    "modified": f.modified.isoformat() if f.modified else None})
    return out


# ---------------------------------------------------------------- party names (step 2b)

def build_party_names(parties_by_item: dict[str, list[dict]], user_company: dict[str, str],
                      admin_names: dict[str, str], previous: dict[str, dict]
                      ) -> tuple[dict, dict, list[str]]:
    """(`company_names`, `role_names`, warnings) for `submittal_lookups` (Definitions
    "Company-id names"). Order: a name the payload carried next to the id; the Admin read
    (`admin_names`, "company:<id>" / "role:<id>" -> name; empty when refused: the previous
    admin names stay); a name an ACC export import stored (`previous` entries with source
    "export", `backend.import_submittal_export`; kept as they are); else, companies only,
    learned from users: in a ball-in-court slot
    holding exactly one company and users whose `people.company` all agree, that item votes
    for the name; a company is named once two items agree and none disagrees (a
    disagreement leaves it unnamed: `company_name_conflict:<n>`). `unnamed_companies:<n>`
    counts the company ids left unnamed."""
    payload: dict[tuple[str, str], str] = {}
    seen: dict[str, set[str]] = {"company": set(), "role": set()}
    votes: dict[str, list[str | None]] = {}
    for sid in sorted(parties_by_item):
        parties = parties_by_item[sid] or []
        for p in parties:
            kind, pid = p.get("kind"), p.get("id")
            if kind in seen and pid:
                seen[kind].add(pid)
                if p.get("name"):
                    payload.setdefault((kind, pid), str(p["name"]).strip())
        ball = [p for p in parties if p.get("role") == "ball"]
        companies = {p["id"] for p in ball if p.get("kind") == "company" and p.get("id")}
        users = [p["id"] for p in ball if p.get("kind") == "user" and p.get("id")]
        if len(companies) == 1 and users:
            names = {user_company[u].strip() for u in users if (user_company.get(u) or "").strip()}
            if names:
                votes.setdefault(next(iter(companies)), []).append(
                    next(iter(names)) if len(names) == 1 else None)

    def admin_of(kind: str) -> dict[str, str]:
        fresh = {k.split(":", 1)[1]: v for k, v in (admin_names or {}).items()
                 if k.startswith(kind + ":") and v}
        if fresh:
            return fresh
        prev = previous.get(f"{kind}_names") or {}
        return {k: v["name"] for k, v in prev.items()
                if isinstance(v, dict) and v.get("source") == "admin" and v.get("name")}

    def exported_of(kind: str) -> dict[str, dict]:
        prev = previous.get(f"{kind}_names") or {}
        return {k: dict(v) for k, v in prev.items()
                if isinstance(v, dict) and v.get("source") == "export" and v.get("name")}

    out: dict[str, dict[str, dict]] = {"company": {}, "role": {}}
    for kind in ("company", "role"):
        admin = admin_of(kind)
        exported = exported_of(kind)
        for pid in sorted(seen[kind] | set(admin) | set(exported)):
            if (kind, pid) in payload:
                out[kind][pid] = {"name": payload[(kind, pid)], "source": "payload"}
            elif pid in admin:
                out[kind][pid] = {"name": admin[pid], "source": "admin"}
            elif pid in exported:
                out[kind][pid] = exported[pid]
    conflicts = 0
    for cid, vs in sorted(votes.items()):
        if cid in out["company"]:
            continue
        names = set(vs)
        if None in names or len(names) > 1:
            conflicts += 1
        elif len(vs) >= 2:
            out["company"][cid] = {"name": vs[0], "source": "learned"}
    warnings = []
    if conflicts:
        warnings.append(f"company_name_conflict:{conflicts}")
    unnamed = len(seen["company"] - set(out["company"]))
    if unnamed:
        warnings.append(f"unnamed_companies:{unnamed}")
    return out["company"], out["role"], warnings


def _lookup_lists(lk) -> dict[str, dict]:
    return {
        "responses": {r.key: {"label": r.label, "category": r.category, "active": r.active}
                      for r in lk.responses},
        "types": dict(lk.types), "specs": dict(lk.specs), "packages": dict(lk.packages),
        "states": dict(lk.state_labels),
    }


# ---------------------------------------------------------------- store-only re-derivation

def _dry_counts(rows: list[SubmittalDerivation], stored: dict[str, tuple],
                marks: dict[str, dict[int, dict]] | None = None) -> dict:
    """What `apply_submittal_derivations` would count, without writing (the preview);
    `marks` (`Store.submittal_revision_marks`): the revision rows' counts too."""
    out = {"marked": 0, "unmarked": 0, "regrouped": 0, "rescoped": 0, "unchanged": 0,
           "revisionsMarked": 0, "revisionsUnmarked": 0}
    for r in rows:
        for rv in r.revisions:
            had = ((marks or {}).get(r.id) or {}).get(rv.revision, {}).get(
                "nya_first_seen_at") is not None
            if had and rv.unmark:
                out["revisionsUnmarked"] += 1
            elif not had and rv.nya_first_seen_at is not None:
                out["revisionsMarked"] += 1
        mark, group, in_scope = stored[r.id][:3]
        changed = False
        if r.unmark and mark is not None:
            out["unmarked"] += 1
            changed = True
        elif r.took_part and mark is None:
            out["marked"] += 1
            changed = True
        if group != r.view_group:
            out["regrouped"] += 1
            changed = True
        if bool(in_scope) != bool(r.in_scope):
            out["rescoped"] += 1
            changed = True
        if not changed:
            out["unchanged"] += 1
    return out


def rederive_submittals(store, project_id: str, *, nya: NyaParties, setup_parties: frozenset,
                        scope_pred: Callable[[dict], bool], now,
                        removed_setup: frozenset = frozenset(), dry_run: bool = False) -> dict:
    """Store only (no source): recompute every stored item's mark, `seen_by`, group,
    Received / Responded and scope flag from its stored list parties and stored revisions'
    tasks, written through `apply_submittal_derivations` (each row only when it differs).
    Marks are never cleared, except for an item whose `nya_seen_by` keys are all `setup` keys
    of `removed_setup` parties and that no current party matches (the setup-party undo).
    The caller holds the submittal sync lock and passes `nya =
    submittal_parties.stored_nya_parties(...)` (with a new setup value applied, if any).
    `dry_run`: the same counts, nothing written (the NYA-parties preview; no lock needed)."""
    clock = _clock(now if now is not None else (lambda: datetime.now(UTC)))
    setup = frozenset(setup_parties)
    stored_account = submittal_parties.account_parties(store, project_id)
    account = frozenset((set(nya) - set(setup)) | (set(stored_account) & set(nya)))
    ctx = NyaContext(frozenset(nya), account, setup, scope_pred)
    removed = {f"setup:{k}:{i}" for k, i in removed_setup}
    rows = []
    stored: dict[str, tuple] = {}
    items = store.submittal_rederive_rows(project_id)
    marks = store.submittal_revision_marks(project_id, [item.id for item, _ in items])
    stamp = clock()  # one time for every row this re-derivation marks
    revision_count = 0
    for item, derived in items:
        derived = derived or {}
        stored[item.id] = (derived.get("nya_first_seen_at"), derived.get("view_group"),
                           item.in_scope)
        parties = merged_parties(derived.get("parties") or [], derived.get("revisions"),
                                 derived.get("parties") or [])
        marked = derived.get("nya_first_seen_at") is not None
        d = derive(item.state, item.revision, parties, derived.get("revisions"), item.data,
                   ctx, inaccessible=item.inaccessible_at is not None, marked=marked)
        stored_keys = set(derived.get("nya_seen_by") or [])
        unmark = (marked and not d["took_part"] and bool(stored_keys)
                  and stored_keys <= removed)
        if unmark:
            d["received_at"] = d["responded_at"] = None
        revs, _warnings = revision_rows(
            item.state, item.revision, parties, derived.get("revisions"), item.data, ctx,
            stored_rows=marks.get(item.id), inaccessible=item.inaccessible_at is not None,
            has_detail=bool(item.has_detail), now=stamp, removed=removed)
        revision_count += len(revs)
        rows.append(SubmittalDerivation(
            id=item.id, took_part=d["took_part"], seen_by=d["seen_by"],
            view_group=d["view_group"], in_scope=bool(scope_pred(item.data)),
            received_at=d["received_at"], responded_at=d["responded_at"], unmark=unmark,
            revisions=revs))
    if not rows:
        return {"marked": 0, "unmarked": 0, "regrouped": 0, "rescoped": 0, "unchanged": 0,
                "revisionsMarked": 0, "revisionsUnmarked": 0, "items": 0, "revisionRows": 0}
    if dry_run:
        out = _dry_counts(rows, stored, marks)
    else:
        out = dict(store.apply_submittal_derivations(project_id, rows, now=stamp))
    out["items"] = len(rows)
    out["revisionRows"] = revision_count
    return out


# ---------------------------------------------------------------- the run

def _pick_ok(store, project_id: str, expect_platform) -> bool:
    from backend.sync import NO_PICK_CHECK

    if expect_platform is NO_PICK_CHECK:  # tests only: still requires the kind enabled
        project = store.get_project(project_id)
        return bool(project) and KIND in item_kinds.enabled_kinds(project)
    return sync_core.pick_still_valid(store, project_id, expect_platform, kind=KIND)


class _Run:
    """One locked submittal run (state + counters). Store writes happen on this thread only;
    crawl workers only call the source."""

    def __init__(self, source, store, project_id: str, kind: str, profile: str, lock,
                 now: Callable[[], datetime], caps: dict[str, int], by_id_cap: int,
                 call_budget: int | None, open_pass: bool, record: sync_core.RunRecord,
                 expect_platform=None):
        self.source = source
        self.expect_platform = expect_platform
        self.store = store
        self.pid = project_id
        self.kind = kind
        self.profile = profile
        self.lock = lock
        self.now = now
        self.caps = caps
        self.by_id_cap = by_id_cap
        self.call_budget = call_budget
        self.open_pass = open_pass
        self.record = record
        self.counts: dict[str, int] = {}
        self.warnings: list[str] = []
        self.durations: dict[str, int] = {}
        self.calls0 = _calls(source)
        self.gen = _credentials_version(store, project_id)
        self.stored: dict[str, tuple] = {}
        self.listed_ids: set[str] = set()
        self.relisted_inaccessible: list[str] = []
        self.upserted_parties: dict[str, list[dict]] = {}
        self.list_complete = False
        self.list_ok = True
        self.max_updated: datetime | None = None
        self.ctx: NyaContext | None = None
        self.account = None
        self.admin_names: dict[str, str] = {}

    # -------------------------------------------------- bookkeeping

    def count(self, key: str, n: int = 1) -> None:
        if n:
            self.counts[key] = self.counts.get(key, 0) + int(n)

    def warn(self, code: str) -> None:
        if code not in self.warnings:
            self.warnings.append(code)

    def warn_revisions(self, warnings: Iterable[str]) -> None:
        """Revision warnings (`revision_missing`, `revision_ahead`, `revision_vanished:<n>`):
        each a run warning, counted by its code."""
        for w in warnings:
            self.warn(w)
            self.count(w.split(":", 1)[0])

    def guard(self) -> None:
        """Before each batch and right before writing what was read: heartbeat, then
        `Fenced` on a lost lock, a changed connection, or a changed platform pick / kind
        switch (nothing read under the old state is written)."""
        self.record.guard(self.lock, lambda: _credentials_version(self.store, self.pid),
                          self.gen)
        if not _pick_ok(self.store, self.pid, self.expect_platform):
            raise sync_core.Fenced("platform project or kind changed")

    def calls(self) -> int:
        return _calls(self.source) - self.calls0

    def budget_left(self) -> int | None:
        if self.call_budget is None:
            return None
        return self.call_budget - self.calls()

    def spend(self) -> None:
        """Before one source read: stop when the call budget is spent."""
        left = self.budget_left()
        if left is not None and left <= 0:
            raise _BudgetStop()

    # -------------------------------------------------- steps

    def nya_parties(self) -> None:
        """Steps 1 / 1b: the account's parties (stored, guarded), NYA's set from the store,
        and a store-only re-derivation when the set changed since it was last applied."""
        self.spend()
        acct = self.source.account(refresh=self.profile != "on_open")
        self.account = acct
        self.guard()
        # company_role_known False is settled after the list (`company_check`): it matters
        # only when a company / role party shows up
        known = {"company_role_known": True} if acct.company_role_known else {}
        self.store.set_kind_state(self.pid, KIND, account_parties=sorted(acct.parties),
                                  **known)
        setup = submittal_parties.setup_parties(self.store, self.pid)
        nya = submittal_parties.stored_nya_parties(self.store, self.pid)
        self.ctx = NyaContext(nya, frozenset(acct.parties) & nya, setup,
                              scope_predicate(self.store, self.pid))
        h = submittal_parties.party_hash(nya)
        # picks a "What counts as NYA" confirm removed whose marks no pass undid yet (it
        # failed, or submittals were off)
        pending = nya_parties.pending_removals(
            nya_parties.stored_doc(self.store, self.pid).get("value"))
        if (pending or self.store.get_kind_state(self.pid, KIND).get("involvement_hash") != h
                or self.store.item_health(self.pid, KIND).get("revision_rows_missing", 0) > 0):
            out = rederive_submittals(self.store, self.pid, nya=nya, setup_parties=setup,
                                      scope_pred=self.ctx.scope_pred, now=self.now,
                                      removed_setup=pending)
            self.count("rederived", out.get("items", 0))
            self.store.set_kind_state(self.pid, KIND, involvement_hash=h)
            if pending:
                nya_parties.clear_pending(self.store, self.pid, pending)
        for note in acct.notes:
            if note in EXPECTED_ACCOUNT_NOTES:
                self.count(note)  # expected (A11): counted, never a warning
            elif note != NYA_COMPANY_UNKNOWN:
                self.warn(note)

    def company_check(self) -> None:
        """When the source could not tell NYA's company / role: stored `company_role_known`
        stays False (the views' informational "only the connected person is matched" notice,
        plus the run warning `nya_company_unknown`) only while some company / role party
        takes part in a stored or listed item and setup names none. When every such party is
        a person (UCSF: 50/50 ball in court, 125/125 review tasks), matching the connected
        account is enough: stored True, no notice, no warning."""
        acct = self.account
        if acct is None or acct.company_role_known:
            return
        setup = submittal_parties.setup_parties(self.store, self.pid)
        parties = [p for _, d in self.stored.values() for p in d.get("parties") or []]
        parties += [p for ps in self.upserted_parties.values() for p in ps]
        needed = any(p.get("kind") in ("company", "role")
                     and p.get("role") in submittal_rules.TOOK_PART_ROLES for p in parties)
        unknown = needed and not any(k in ("company", "role") for k, _ in setup)
        self.guard()
        self.store.set_kind_state(self.pid, KIND, company_role_known=not unknown)
        if unknown:
            self.warn(NYA_COMPANY_UNKNOWN)

    def lookups(self) -> dict[str, str]:
        """Step 2 (never on open): the source's lookups into `submittal_lookups` (guarded).
        Returns the Admin party names ("kind:id" -> name) for step 2b."""
        try:
            self.spend()
            lk = self.source.lookups()
        except SourceError as e:
            if e.code in ("not_supported", "forbidden"):
                raise
            logger.warning("submittal sync %s: lookups failed: %s", self.pid, e)
            self.warn("lookups_failed")
            return {}
        if sum((getattr(self.source, "count_mismatches", None) or {}).values()):
            self.warn(LOOKUPS_INCOMPLETE)
        self.guard()
        if self.store.set_submittal_lookups(self.pid, _lookup_lists(lk), now=self.now()):
            self.count("lookups_changed")
        return dict(lk.party_names)

    def load_stored(self) -> None:
        t0 = time.monotonic()
        self.stored = {item.id: (item, derived or {})
                       for item, derived in self.store.submittal_rederive_rows(self.pid)}
        self.durations["load_stored"] = int((time.monotonic() - t0) * 1000)

    def _upsert_row(self, rec: SubmittalRecord, stored_rows: dict | None = None, *,
                    now: datetime) -> SubmittalUpsert:
        item, derived = self.stored.get(rec.source_id, (None, {}))
        revs_stored = derived.get("revisions")
        parties = parties_json(rec, revisions_from_json(revs_stored))
        data = record_json(rec)
        inaccessible = item is not None and item.inaccessible_at is not None
        d = derive(rec.state, rec.revision, parties, revs_stored, data, self.ctx,
                   inaccessible=inaccessible, marked=False)
        revs, warnings = revision_rows(
            rec.state, rec.revision, parties, revs_stored, data, self.ctx,
            stored_rows=stored_rows, inaccessible=inaccessible,
            has_detail=bool(item is not None and item.has_detail), now=now)
        self.warn_revisions(warnings)
        if rec.state == "unknown":
            self.warn(f"unknown_state:{rec.status_label or 'unlabelled'}")
        for key in rec.unmapped_filled:
            self.warn(f"unmapped_source_field:{key}")
        self.upserted_parties[rec.source_id] = parties
        return SubmittalUpsert(
            id=rec.source_id, data=data, number=rec.number, number_sort=rec.number_sort,
            title=rec.title, state=rec.state, revision=rec.revision,
            spec_section=rec.spec_section, package=rec.package, due_date=rec.due_date,
            required_on_site_date=rec.required_on_site_date,
            source_updated_at=rec.updated_at, parties=parties,
            in_scope=bool(self.ctx.scope_pred(data)), took_part=d["took_part"],
            view_group=d["view_group"], seen_by=d["seen_by"], revisions=revs)

    def upsert(self, records: Iterable[SubmittalRecord]) -> None:
        rows = []
        records = list(records)
        bad = [r for r in records if r.source_id and submittal_revisions.SEP in r.source_id]
        if bad:  # a `~` would make a row key ambiguous: never stored
            self.warn(BAD_SOURCE_ID)
            self.count(BAD_SOURCE_ID, len(bad))
        records = [r for r in records
                   if r.source_id and submittal_revisions.SEP not in r.source_id]
        marks = self.store.submittal_revision_marks(self.pid, [r.source_id for r in records])
        # one time for the call: a new row's first_seen_at and its planned mark are the same
        # instant (`newState` per row)
        now = self.now()
        for rec in records:
            rows.append(self._upsert_row(rec, marks.get(rec.source_id), now=now))
            item = self.stored.get(rec.source_id, (None, {}))[0]
            if item is not None and item.inaccessible_at is not None and rec.state != "void":
                self.relisted_inaccessible.append(rec.source_id)
        if not rows:
            return
        self.guard()  # nothing read under an old connection / pick / lock is written
        out = self.store.upsert_submittals(self.pid, rows, now=now)
        for k in ("inserted", "updated", "unchanged"):
            self.count(k, out.get(k, 0))

    def _paged(self, updated_from: date | None, state: str | tuple[str, ...] | None = None
               ) -> tuple[list[SubmittalRecord], bool, int | None]:
        """Every listed record once (deduplicated by id: an unsorted ACC list repeats rows
        across pages, Task 0 check 6), whether the distinct ids match the source's total, and
        that total. `state`: only that neutral state's items (a tuple: those states').
        Pages are fetched `LIST_WORKERS` at a time (one at a time under a call budget) and
        consumed in offset order (`page_verified`): the same records as one page at a time."""
        totals: list[int | None] = [None]
        kw = {} if state is None else {"state": state}

        def fetch(offset: int):  # on pool threads too: only the source, never the store
            self.spend()
            page = self.source.list_items(updated_from=updated_from, offset=offset, **kw)
            return list(page.items), page.total

        def consumed(n: int, total: int | None) -> None:  # the run's thread, in page order
            if total is not None:
                totals[0] = int(total)
            if n % LIST_HEARTBEAT_PAGES == 0:
                self.record.heartbeat()  # a long list never reads as a stopped run
        workers = 1 if self.call_budget is not None else LIST_WORKERS
        rows, ok = page_verified(fetch, page_size=PAGE_SIZE, workers=workers, on_page=consumed)
        unique = list({r.source_id: r for r in rows}.values())
        if len(unique) < len(rows):
            self.count("list_repeats", len(rows) - len(unique))
        total = totals[0]
        if total is not None:
            ok = len(unique) == total
        return unique, ok, total

    def _recover_list(self, updated_from: date | None,
                      records: list[SubmittalRecord]) -> list[SubmittalRecord]:
        """The list came back short of its total (repeated rows hid others): list again
        state by state (smaller lists) and add the items not seen yet (`list_recovered`)."""
        seen = {r.source_id for r in records}
        added: dict[str, SubmittalRecord] = {}
        for state in LIST_RECOVERY_STATES:
            rows, _, _ = self._paged(updated_from, state)
            for r in rows:
                if r.source_id not in seen:
                    added.setdefault(r.source_id, r)
        self.count("list_recovered", len(added))
        return records + list(added.values())

    def list_and_upsert(self, watermark: datetime | None) -> bool:
        """Steps 3 / 4: list (full: everything; incremental: from the watermark's UTC date
        minus one day) and upsert. A list short of its total is recovered state by state
        (`_recover_list`); still short: `search_count_mismatch` and an incremental run keeps
        its old watermark (an unseen change is listed again next time). Returns whether the
        count matched."""
        updated_from = None
        if self.kind == "incremental" and watermark is not None:
            updated_from = (watermark.astimezone(UTC) - timedelta(days=1)).date()
        t0 = time.monotonic()
        records, count_ok, total = self._paged(updated_from)
        if not count_ok and total is not None and len(records) < total:
            records = self._recover_list(updated_from, records)
            # an item created mid-run can come back from recovery without the first
            # total counting it: at least the total is complete
            count_ok = len(records) >= total
        self.durations["list"] = int((time.monotonic() - t0) * 1000)
        self.count("listed", len(records))
        self.list_ok = count_ok
        if not count_ok:
            self.warn(SEARCH_COUNT_MISMATCH)
        self.listed_ids = {r.source_id for r in records}
        stamps = [r.updated_at for r in records if r.updated_at is not None]
        self.max_updated = max(stamps) if stamps else None
        t1 = time.monotonic()
        self.upsert(records)
        self.durations["upsert"] = int((time.monotonic() - t1) * 1000)
        self.list_complete = True
        return count_ok

    def open_pass_step(self) -> None:
        """Step 3b: every open item's list-level fields (ball in court, state) without the
        `updatedAt` filter, so group 1 follows ball moves that never touch `updatedAt`.
        Background / manual: the open states' list (S1), else the whole list; on open: by id."""
        if self.profile == "on_open":
            return self._open_pass_by_id()
        t0 = time.monotonic()
        try:
            if not (OPEN_STATE_FILTER_PROVED and self._open_pass_filtered()):
                self._open_pass_full()
        finally:
            self.durations["open_pass"] = int((time.monotonic() - t0) * 1000)

    def _open_due(self, records: list[SubmittalRecord]) -> list[SubmittalRecord]:
        """The listed records the open pass upserts: not in this run's list, and open now or
        stored open (an item closed since is written closed)."""
        terminal = submittal_rules.TERMINAL_STATES
        return [r for r in records if r.source_id not in self.listed_ids and (
            r.state not in terminal
            or (self.stored[r.source_id][0].state if r.source_id in self.stored else r.state)
            not in terminal)]

    def _open_pass_full(self) -> None:
        """The whole list, filtered here (the fallback of the open states' list)."""
        records, _, _ = self._paged(None)
        due = self._open_due(records)
        self.count("open_listed", len(due))
        self.upsert(due)

    def _open_pass_filtered(self) -> bool:
        """The open states' list (`OPEN_PASS_STATES`), plus a by-id read of each stored item
        whose stored state is open (or unknown) that neither this list nor the run's list
        holds: it left the open states without a move of `updatedAt` (closed, voided, back to
        draft), was deleted or turned private. A record is upserted (so a closed item leaves
        group 1 now, as with the whole list); a private one (403) is marked inaccessible as in
        step 5 (later passes skip it); a gone one is left to the full run's step 5 (counted);
        a 429 stops the reads (`open_pass_rate_limited`, the reads so far are kept). False (nothing written) when the list is short of its total or more
        than `OPEN_MISSING_BY_ID_CAP` stored open items are missing: the caller lists all."""
        records, ok, _ = self._paged(None, OPEN_PASS_STATES)
        if not ok:
            self.count("open_filter_fallback")
            return False
        seen = {r.source_id for r in records} | self.listed_ids
        skip = submittal_rules.TERMINAL_STATES | submittal_rules.IGNORED_STATES
        live = self.store.submittal_live_ids(self.pid)
        missing = sorted(sid for sid, (item, _) in self.stored.items()
                         if sid in live and sid not in seen and item.state not in skip
                         and item.inaccessible_at is None)
        if len(missing) > OPEN_MISSING_BY_ID_CAP:
            self.count("open_filter_fallback")
            return False
        due = self._open_due(records)
        self.count("open_listed", len(due))
        read: list[SubmittalRecord] = []
        forbidden: list[str] = []
        gone = failed = tried = 0
        for n, sid in enumerate(missing):
            if n % CRAWL_CHUNK == 0:
                self.guard()  # a lost lock / changed connection is noticed between reads
            self.spend()
            tried += 1
            try:
                rec = self.source.item(sid)
            except SourceError as e:
                if e.code == "not_supported":
                    raise
                if e.code == "rate_limited":  # every next call would be refused too
                    self.warn(OPEN_PASS_RATE_LIMITED)
                    break
                if e.code == "not_found":
                    gone += 1
                elif e.code == "forbidden":
                    forbidden.append(sid)
                else:
                    failed += 1
                continue
            if rec is None:
                gone += 1
            else:
                read.append(rec)
        self.count("open_by_id", tried)
        self.count("open_by_id_gone", gone)
        self.count("open_by_id_forbidden", len(forbidden))
        if failed:
            self.count("open_read_failed", failed)
            self.warn(f"open_read_failed:{failed}")
        self.upsert(due + read)
        self._mark_inaccessible(forbidden)
        return True

    def _mark_inaccessible(self, ids: list[str]) -> None:
        """Items ACC refuses to the account (403): marked inaccessible (as step 5 does), so
        later open passes skip them (the full run retries them every 6 h)."""
        if not ids:
            return
        self.guard()
        marks = self.store.submittal_revision_marks(self.pid, ids)
        for sid in ids:
            item, derived = self.stored.get(sid, (None, {}))
            revs, warnings = _inaccessible_rows(item, derived, self.ctx, marks.get(sid),
                                                self.now())
            self.warn_revisions(warnings)
            self.store.set_submittal_detail_error(self.pid, sid, "forbidden",
                                                  inaccessible=True, now=self.now(),
                                                  revision_rows=revs)
            self.count("inaccessible")

    def _open_pass_by_id(self) -> None:
        """On open (bounded): items stored open with NYA in group 1 or 2, by id, rotating
        through them from where the last on-open pass stopped."""
        ids = sorted(sid for sid, (item, d) in self.stored.items()
                     if item.state in submittal_rules.OPEN_STATES and not item.ignored
                     and d.get("nya_first_seen_at") is not None
                     and d.get("view_group") in (submittal_rules.GROUP_WITH_NYA,
                                                 submittal_rules.GROUP_OPEN_OTHER)
                     and sid not in self.listed_ids)
        if not ids:
            return
        with _ON_OPEN_MU:
            cursor = _ON_OPEN_CURSOR.get(self.pid)
        start = next((i for i, sid in enumerate(ids) if cursor is not None and sid > cursor), 0)
        order = (ids[start:] + ids[:start])[:ON_OPEN_OPEN_PAGES]
        records = []
        skipped = 0
        try:
            for sid in order:
                self.spend()
                try:
                    rec = self.source.item(sid)
                except SourceError as e:
                    if e.code in ("not_supported",):
                        raise
                    if e.code == "rate_limited":  # every next call would be refused too
                        self.warn(OPEN_PASS_RATE_LIMITED)
                        break
                    skipped += 1
                    continue
                finally:
                    with _ON_OPEN_MU:
                        _ON_OPEN_CURSOR[self.pid] = sid
                if rec is not None:
                    records.append(rec)
        finally:
            self.count("open_read", len(records))
            if skipped:
                self.count("open_read_failed", skipped)
                self.warn(f"open_read_failed:{skipped}")
            self.upsert(records)

    def void_list_step(self) -> None:
        """Step 4b (full runs, S2 proved): list the void items (`state="void"`; the plain
        list leaves them out) and upsert the stored ones that are not void yet, so step 5
        reads by id only items gone from both lists. A short void list is a warning
        (`void_count_mismatch`); its items stay due for step 5."""
        t0 = time.monotonic()
        records, ok, _ = self._paged(None, "void")
        self.durations["void_list"] = int((time.monotonic() - t0) * 1000)
        if not ok:
            self.warn(VOID_COUNT_MISMATCH)
        due = []
        for r in records:
            item = self.stored.get(r.source_id, (None, {}))[0]
            if item is None:
                continue  # never stored live: a void item NYA never saw stays out
            self.listed_ids.add(r.source_id)
            if item.state != "void":
                due.append(r)
        self.count("void_listed", len(records))
        self.count("void", sum(1 for r in due if r.state == "void"))
        self.upsert(due)

    def missing_by_id(self) -> None:
        """Step 5 (full, also after a short list): stored live items the list omitted, read by id
        (stored void ones never; inaccessible ones at most every 6 h), up to `by_id_cap`:
        a record upserts (e.g. void), None marks deleted, 403 marks inaccessible; the rest
        stay pending (`missing_unread:<n>`)."""
        now = self.now()
        live = self.store.submittal_live_ids(self.pid)
        candidates = []
        for sid in sorted(live - self.listed_ids):
            item, d = self.stored.get(sid, (None, {}))
            if item is None or item.state == "void":
                continue
            if item.inaccessible_at is not None:
                tried = d.get("detail_attempted_at") or item.inaccessible_at
                if tried is not None and now - tried < INACCESSIBLE_RETRY_EVERY:
                    continue
            candidates.append(sid)
        read = candidates[:self.by_id_cap]
        pending = len(candidates) - len(read)
        gone, records, forbidden = [], [], []
        for n, sid in enumerate(read):
            if n % CRAWL_CHUNK == 0:
                self.guard()
            try:
                rec = self.source.item(sid)
            except SourceError as e:
                if e.code == "forbidden":
                    forbidden.append(sid)
                elif e.code == "not_found":
                    gone.append(sid)
                else:
                    pending += 1
                continue
            if rec is None:
                gone.append(sid)
            else:
                records.append(rec)
        self.count("by_id_read", len(read))
        self.count("void", sum(1 for r in records if r.state == "void"))
        self.guard()  # the reads above are written only under the same lock / connection
        self._mark_inaccessible(forbidden)
        self.upsert(records)
        if gone:
            self.count("deleted", self.store.mark_submittals_deleted(self.pid, gone,
                                                                     now=self.now()))
        if pending > 0:
            self.warn(f"missing_unread:{pending}")

    def party_names(self) -> None:
        """Step 2b (never on open): company / role names into `submittal_lookups`."""
        parties = {sid: list(d.get("parties") or []) for sid, (_, d) in self.stored.items()}
        parties.update(self.upserted_parties)
        previous = self.store.get_submittal_lookups(self.pid)
        companies, roles, warnings = build_party_names(
            parties, self.store.get_companies(self.pid), self.admin_names, previous)
        for w in warnings:
            self.warn(w)
        if self.store.set_submittal_lookups(self.pid, {"company_names": companies,
                                                       "role_names": roles}, now=self.now()):
            self.count("names_changed")

    # -------------------------------------------------- crawls

    def crawl_details(self, ids: list[str], *, fail_fast: bool) -> dict[str, int]:
        """Read and write each item's revisions (workers call the source; this thread
        writes). Returns `{"read", "failed", "changed"}`; the failed ids in `failed_ids`."""
        crawl = DetailCrawl(self.source, self.store, self.pid, self.ctx, self.now,
                            guard=self.guard, spend=self.spend if self.call_budget else None)
        out = crawl.run(ids, fail_fast=fail_fast)
        for w in crawl.warnings:
            self.warn(w)
        for code, n in crawl.revision_counts.items():
            self.count(code, n)
        return out

    def crawl_files(self, ids: list[str]) -> None:
        t0 = time.monotonic()
        failed = 0
        workers = 1 if self.call_budget is not None else max(1, int(
            self.source.crawl_workers(self.now())))
        with ThreadPoolExecutor(workers, thread_name_prefix="sub-files") as ex:
            for start in range(0, len(ids), CRAWL_CHUNK):
                self.guard()
                chunk = ids[start:start + CRAWL_CHUNK]
                trimmed = False
                if self.call_budget is not None:
                    left = self.budget_left() or 0
                    if left <= 0:
                        raise _BudgetStop()
                    trimmed = len(chunk) > left
                    chunk = chunk[:left]
                futures = [(sid, ex.submit(_files_call, self.source, sid)) for sid in chunk]
                results = [(sid, *fut.result()) for sid, fut in futures]
                self.guard()  # written only under the lock / connection they were read with
                for sid, ok, value in results:
                    item = self.store.get_submittal(self.pid, sid)
                    if item is None:
                        continue
                    sig = submittal_rules.files_sig(item.revision, item.source_updated_at)
                    if ok:
                        if self.store.set_submittal_files(self.pid, sid, files_json(value),
                                                          sig, now=self.now()):
                            self.count("files_changed")
                        self.count("files_read")
                    else:
                        failed += 1
                        self.store.set_submittal_files(self.pid, sid, [], sig, error=value,
                                                       now=self.now())
                if trimmed:
                    self._files_done(failed, t0)
                    raise _BudgetStop()
        self._files_done(failed, t0)

    def _files_done(self, failed: int, t0: float) -> None:
        self.count("files_failed", failed)
        if failed:
            self.warn(f"files_failed:{failed}")
        self.durations["files"] = int((time.monotonic() - t0) * 1000)


def _files_call(source, sid: str):
    try:
        return True, source.files(sid)
    except AccAuthExpired:
        raise
    except SourceError as e:
        return False, e.reason or e.code
    except Exception as e:  # noqa: BLE001 - recorded on the item, retried by the next crawl
        return False, error_text(e, limit=200)


def _detail_call(source, sid: str, known, current: dict | None = None):
    """Worker: one item's revisions (source calls only, never the store). `current`: the
    stored record (the current revision's number / dates / response / manager)."""
    try:
        return "ok", source.revisions(sid, known=known, current=current)
    except AccAuthExpired:
        raise
    except SourceError as e:
        if e.code == "forbidden":
            return "forbidden", e.code
        if e.code != "not_found":
            return "error", e.reason or e.code
    except Exception as e:  # noqa: BLE001 - recorded on the item, retried
        return "error", error_text(e, limit=200)
    try:  # revisions 404: is the item gone, void, or still there?
        rec = source.item(sid)
    except AccAuthExpired:
        raise
    except SourceError as e:
        return ("forbidden", e.code) if e.code == "forbidden" else ("error", e.code)
    except Exception as e:  # noqa: BLE001
        return "error", error_text(e, limit=200)
    if rec is None:
        return "gone", None
    if rec.state == "void":
        return "void", rec
    return "error", "revisions_not_found"


class DetailCrawl:
    """The detail crawl over given ids (the run, the backfill and the first crawl share it):
    `source.crawl_workers(now)` workers call only the source; every store write runs on the
    calling thread."""

    def __init__(self, source, store, project_id: str, ctx: NyaContext,
                 now: Callable[[], datetime], *, guard: Callable[[], None],
                 spend: Callable[[], None] | None = None):
        self.source = source
        self.store = store
        self.pid = project_id
        self.ctx = ctx
        self.now = now
        self.guard = guard
        self.spend = spend
        self.warnings: list[str] = []
        self.failed_ids: list[str] = []
        self.voids: list[SubmittalRecord] = []
        self.revision_counts: dict[str, int] = {}

    def _warn_revisions(self, warnings) -> None:
        for w in warnings:
            if w not in self.warnings:
                self.warnings.append(w)
            code = w.split(":", 1)[0]
            self.revision_counts[code] = self.revision_counts.get(code, 0) + 1

    def run(self, ids: list[str], *, fail_fast: bool) -> dict[str, int]:
        out = {"detail_read": 0, "detail_failed": 0, "detail_changed": 0, "inaccessible": 0,
               "deleted": 0, "void": 0}
        tried = 0
        probed = not fail_fast
        workers = 1 if self.spend is not None else max(1, int(
            self.source.crawl_workers(self.now())))
        chunk_size = 1 if self.spend is not None else CRAWL_CHUNK
        with ThreadPoolExecutor(workers, thread_name_prefix="sub-detail") as ex:
            for start in range(0, len(ids), chunk_size):
                self.guard()
                if self.spend is not None:
                    self.spend()
                prepared = []
                for sid in ids[start:start + chunk_size]:  # stored values: this thread
                    item = self.store.get_submittal(self.pid, sid)
                    if item is None or item.deleted_at is not None:
                        continue
                    derived = self.store.get_submittal_derived(self.pid, sid) or {}
                    prepared.append((sid, item, derived, ex.submit(
                        _detail_call, self.source, sid,
                        revisions_from_json(derived.get("revisions")), item.data)))
                results = [(sid, item, derived, *fut.result())
                           for sid, item, derived, fut in prepared]
                if results:
                    self.guard()  # written only under the lock / connection read with
                marks = self.store.submittal_revision_marks(
                    self.pid, [r[0] for r in results]) if results else {}
                for sid, item, derived, outcome, value in results:
                    tried += 1
                    self._write(sid, item, derived, outcome, value, out, marks.get(sid))
                if not probed and tried >= min(len(ids), DETAIL_FAIL_PROBE):
                    probed = True  # fail fast on the first reads only
                    if (tried >= DETAIL_FAIL_MIN
                            and out["detail_failed"] >= DETAIL_FAIL_FRACTION * tried):
                        raise _DetailFailing()
        if self.voids:
            out["void"] += len(self.voids)
        if out["detail_failed"]:
            self.warnings.append(f"detail_failed:{out['detail_failed']}")
        return out

    def _write(self, sid, item, derived, outcome, value, out, stored_rows=None) -> None:
        now = self.now()
        if outcome == "ok":
            revs = revisions_json(value)
            parties = merged_parties(derived.get("parties") or [], revs)
            marked = derived.get("nya_first_seen_at") is not None
            d = derive(item.state, item.revision, parties, revs, item.data, self.ctx,
                       inaccessible=False, marked=marked)
            rows, warnings = revision_rows(item.state, item.revision, parties, revs, item.data,
                                           self.ctx, stored_rows=stored_rows,
                                           inaccessible=False, has_detail=True, now=now)
            self._warn_revisions(warnings)
            sig = submittal_rules.detail_sig(item.revision, item.source_updated_at, item.state)
            try:
                changed = self.store.set_submittal_detail(
                    self.pid, sid, revisions=revs, parties=parties,
                    received_at=d["received_at"], responded_at=d["responded_at"],
                    took_part=d["took_part"], view_group=d["view_group"], sig=sig, now=now,
                    seen_by=d["seen_by"], revision_rows=rows)
            except KeyError:
                return
            out["detail_read"] += 1
            out["detail_changed"] += int(bool(changed))
        elif outcome == "forbidden":
            rows, warnings = _inaccessible_rows(item, derived, self.ctx, stored_rows, now)
            self._warn_revisions(warnings)
            self.store.set_submittal_detail_error(self.pid, sid, "forbidden",
                                                  inaccessible=True, now=now,
                                                  revision_rows=rows)
            out["inaccessible"] += 1
        elif outcome == "gone":
            out["deleted"] += self.store.mark_submittals_deleted(self.pid, [sid], now=now)
        elif outcome == "void":
            self.voids.append(value)
            self._upsert_void(value, item, stored_rows)
        else:
            self.store.set_submittal_detail_error(self.pid, sid, str(value or "failed"),
                                                  inaccessible=False, now=now)
            out["detail_failed"] += 1
            self.failed_ids.append(sid)

    def _upsert_void(self, rec: SubmittalRecord, item=None, stored_rows=None) -> None:
        derived = self.store.get_submittal_derived(self.pid, rec.source_id) or {}
        parties = parties_json(rec, revisions_from_json(derived.get("revisions")))
        data = record_json(rec)
        d = derive(rec.state, rec.revision, parties, derived.get("revisions"), data, self.ctx,
                   inaccessible=False, marked=False)
        now = self.now()  # the planned marks and a new row's first_seen_at: one instant
        rows, warnings = revision_rows(
            rec.state, rec.revision, parties, derived.get("revisions"), data, self.ctx,
            stored_rows=stored_rows, inaccessible=False,
            has_detail=bool(item is not None and item.has_detail), now=now)
        self._warn_revisions(warnings)
        self.store.upsert_submittals(self.pid, [SubmittalUpsert(
            id=rec.source_id, data=data, number=rec.number, number_sort=rec.number_sort,
            title=rec.title, state=rec.state, revision=rec.revision,
            spec_section=rec.spec_section, package=rec.package, due_date=rec.due_date,
            required_on_site_date=rec.required_on_site_date, source_updated_at=rec.updated_at,
            parties=parties, in_scope=bool(self.ctx.scope_pred(data)),
            took_part=d["took_part"], view_group=d["view_group"], seen_by=d["seen_by"],
            revisions=rows)], now=now)


def _resolve_caps(kind: str, profile: str, detail_cap, files_cap, open_slice) -> dict:
    base = SUBMITTAL_CAPS["full" if kind == "full" else profile]
    return {"detail": base["detail"] if detail_cap is None else int(detail_cap),
            "files": base["files"] if files_cap is None else int(files_cap),
            "slice": base["slice"] if open_slice is None else int(open_slice)}


def run_submittal_sync(source, store, project_id: str, mode: str, *, expect_platform,
                       now: Callable[[], datetime] = sync_core._utcnow, lock=None,
                       trigger: str | None = None, profile: str = "manual",
                       open_pass: bool = True, detail_cap: int | None = None,
                       files_cap: int | None = None, open_slice: int | None = None,
                       by_id_cap: int = BY_ID_CAP, call_budget: int | None = None) -> dict:
    """Run one submittal sync; the result has `backend.sync.run_sync`'s shape and status
    words (`ok | warning | error | skipped`). `lock`: an already-held submittal (class 4)
    lock, used as it is (never taken again); None: the run takes it itself and returns
    `skipped` when it is held. Under the lock: the platform pick and the kind switch are
    re-checked (`skipped` / `platform_project_changed`, nothing written). An incremental
    without a watermark runs full (on open: `skipped` / `full_sync_required`).

    `profile` (incremental runs): `background` (scheduled: lookups, refreshed account, open
    pass, detail 48 + open slice 40, files 24), `manual` (Sync now / reconnect / CLI: the
    same without the slice), `on_open` (no lookups, cached account, bounded open pass by id,
    detail / files 24, no slice, `call_budget` default ON_OPEN_CALL_BUDGET: past it the run
    stops with `budget_stopped` and stays `ok`). Full runs: detail 1200, files 600, slice
    40, plus the void list (`VOID_LIST_PROVED`). Caps: `SUBMITTAL_CAPS`. The source
    calls are recorded on the run row (`record_run_extras`) by the run itself."""
    if mode not in MODES:
        raise ValueError(f"invalid sync mode {mode!r}")
    if profile not in PROFILES:
        raise ValueError(f"invalid profile {profile!r}")
    if lock is not None:
        return _run_locked(source, store, project_id, mode, lock, now, trigger, profile,
                           open_pass, detail_cap, files_cap, open_slice, by_id_cap,
                           call_budget, expect_platform)
    cm, held = sync_core.acquire_sync_lock(store, project_id, time.sleep, 0.0, 0.0, kind=KIND)
    if held is None:
        logger.info("submittal sync %s %s skipped: another sync holds the lock", project_id,
                    mode)
        return sync_core.result("skipped", mode)
    try:
        return _run_locked(source, store, project_id, mode, held, now, trigger, profile,
                           open_pass, detail_cap, files_cap, open_slice, by_id_cap,
                           call_budget, expect_platform)
    finally:
        cm.__exit__(None, None, None)


def _run_locked(source, store, project_id, mode, lock, now, trigger, profile, open_pass,
                detail_cap, files_cap, open_slice, by_id_cap, call_budget,
                expect_platform) -> dict:
    if not _pick_ok(store, project_id, expect_platform):
        logger.info("submittal sync %s %s skipped: platform project, account or kind changed",
                    project_id, mode)
        return sync_core.result("skipped", mode, error=PLATFORM_PICK_CHANGED)
    kind, watermark = mode, None
    if mode == "incremental":
        inc = store.get_sync_state(project_id, "incremental", item_kind=KIND) or {}
        watermark = inc.get("watermark")
        if watermark is None:
            if profile == "on_open":
                return sync_core.result("skipped", mode, error=FULL_SYNC_REQUIRED)
            kind = "full"  # no full run yet: list everything (as RFIs' full fallback)
    if kind == "incremental" and profile == "on_open" and call_budget is None:
        call_budget = ON_OPEN_CALL_BUDGET
    caps = _resolve_caps(kind, profile, detail_cap, files_cap, open_slice)
    run_start = now()
    t0 = time.monotonic()
    record = sync_core.RunRecord(store, project_id, kind, item_kind=KIND,
                                 trigger=trigger or "cli")
    record.begin()
    run = _Run(source, store, project_id, kind, profile, lock, now, caps, by_id_cap,
               call_budget if kind == "incremental" else None, open_pass, record,
               expect_platform=expect_platform)
    error: str | None = None
    finished = False
    try:
        run.guard()
        run.nya_parties()
        if not (profile == "on_open" and kind == "incremental"):
            t_lk = time.monotonic()
            run.admin_names = run.lookups()
            run.durations["lookups"] = int((time.monotonic() - t_lk) * 1000)
        run.load_stored()
        run.list_and_upsert(watermark)
        if kind == "incremental" and open_pass:
            run.open_pass_step()
        if kind == "full" and VOID_LIST_PROVED:
            run.void_list_step()
        if kind == "full":
            # also when the list is still short: the items it missed are read by id
            t_by_id = time.monotonic()
            run.missing_by_id()
            run.durations["by_id"] = int((time.monotonic() - t_by_id) * 1000)
        run.company_check()
        if not (profile == "on_open" and kind == "incremental"):
            run.party_names()
        t1 = time.monotonic()
        due = list(dict.fromkeys(run.relisted_inaccessible[:caps["detail"]] + store
                                 .submittal_detail_due(project_id, limit=caps["detail"],
                                                       open_slice=caps["slice"], now=now())))
        out = run.crawl_details(due, fail_fast=True)
        for k, v in out.items():
            run.count(k, v)
        run.durations["detail"] = int((time.monotonic() - t1) * 1000)
        run.crawl_files(store.submittal_files_due(project_id, limit=caps["files"]))
        run.guard()
        finished = True
    except _BudgetStop:
        run.count("budget_stopped")
        finished = run.list_complete
    except _DetailFailing:
        error = DETAIL_FAILING
    except sync_core.ProjectGone:
        logger.info("submittal sync %s %s stopped: project deleted", project_id, kind)
        error = sync_core.PROJECT_DELETED
    except sync_core.Fenced as e:
        logger.error("submittal sync %s %s fenced: %s", project_id, kind, e)
        error = "fenced"
    except AccAuthExpired:
        logger.warning("submittal sync %s %s: ACC disconnected", project_id, kind)
        error = "acc_disconnected"
    except SourceError as e:
        logger.warning("submittal sync %s %s: source error %s", project_id, kind, e)
        error = _source_error_code(e)
    except Exception as e:  # noqa: BLE001 - recorded in the sync state, never crashes the caller
        logger.exception("submittal sync %s %s failed", project_id, kind)
        error = error_text(e, limit=500)

    new_watermark = None
    if not error and finished and run.list_complete:
        new_watermark = run.max_updated
        if new_watermark is None and kind == "full":
            new_watermark = run_start
        if kind == "incremental" and new_watermark is not None and watermark is not None:
            new_watermark = max(new_watermark, watermark)
        if not run.list_ok:
            # a short list: list the same window again next time (full: the incremental
            # watermark stays where it was, so the items the list missed are seen later)
            new_watermark = watermark if kind == "incremental" else None
    if not error and kind == "full" and finished:
        _maybe_detail_complete(store, project_id, now)
    run.counts["changed"] = sum(run.counts.get(k, 0) for k in (
        "inserted", "updated", "deleted", "detail_changed", "files_changed"))
    run.counts["source_calls"] = run.calls()
    run.durations["total"] = int((time.monotonic() - t0) * 1000)
    status = "error" if error else ("warning" if run.warnings else "ok")
    result = record.finish(status, run.counts, run.warnings, error, new_watermark,
                           run.durations)
    if error == sync_core.PROJECT_DELETED:
        result = {**result, "status": "skipped"}  # back-off unchanged; listed nowhere again
    sync_core.record_run_extras(store, project_id, result, {"submittals": run.calls()},
                                item_kind=KIND, now=now)
    return result


def _maybe_detail_complete(store, project_id: str, now: Callable[[], datetime]) -> bool:
    """Set `detail_complete_at` once every live, not ignored item had a detail attempt
    (never cleared). True when it is set (now or before)."""
    state = store.get_sync_state(project_id, "full", item_kind=KIND) or {}
    if state.get("detail_complete_at") is not None:
        return True
    if store.submittal_detail_unattempted(project_id, limit=1):
        return False
    store.set_submittal_detail_state(project_id, detail_complete_at=now())
    return True


# ---------------------------------------------------------------- backfill + first crawl

def backfill_submittal_details(source, store, project_id: str, *, expect_platform,
                               batch: int = BACKFILL_BATCH,
                               yield_seconds: float = BACKFILL_YIELD_SECONDS,
                               max_batches: int | None = None,
                               now: Callable[[], datetime] = sync_core._utcnow,
                               sleep: Callable[[float], None] = time.sleep,
                               lock_wait: float | None = None,
                               lock_retry: float | None = None) -> dict:
    """Read every due item's detail once (never attempted first, then failing / changed
    ones), `batch` items per hold of the submittal lock, the lock released for
    `yield_seconds` between batches. Afterwards, when every live, not ignored item had an
    attempt, sets `detail_complete_at` (whatever failed). Status: `ok` (nothing left),
    `warning` + `detail_failing_items:<n>` (only items tried in this pass and failed again
    are left), `incomplete` (items never tried in this pass are still due, or the lock never
    came free), `skipped` (pick / kind changed), `error` (`detail_failing`: most of a batch
    failed, or a source error)."""
    failed: set[str] = set()
    warnings: list[str] = []
    lock_wait = BACKFILL_LOCK_WAIT_SECONDS if lock_wait is None else lock_wait
    lock_retry = BACKFILL_LOCK_RETRY_SECONDS if lock_retry is None else lock_retry

    def due() -> list[str]:
        return store.submittal_detail_due(project_id, limit=1_000_000, open_slice=0,
                                          now=now())

    def lock_factory():
        return sync_core.waiting_sync_lock(store, project_id, sleep, lock_wait, lock_retry,
                                           kind=KIND)

    def run_batch(ids: list[str], held) -> dict:
        if not _pick_ok(store, project_id, expect_platform):
            return {"status": "skipped", "error": PLATFORM_PICK_CHANGED, "tried": ids}
        nya = submittal_parties.stored_nya_parties(store, project_id)
        setup = submittal_parties.setup_parties(store, project_id)
        ctx = NyaContext(nya, submittal_parties.account_parties(store, project_id) & nya,
                         setup, scope_predicate(store, project_id))
        gen = _credentials_version(store, project_id)

        def guard():
            # before each chunk and right before writing its reads: the batch's lock is
            # still held, the connection and the pick / kind switch unchanged
            if not held.alive():
                raise sync_core.Fenced("sync lock lost")
            if _credentials_version(store, project_id) != gen:
                raise sync_core.Fenced("ACC connection changed")
            if not _pick_ok(store, project_id, expect_platform):
                raise sync_core.Fenced("platform project or kind changed")

        crawl = DetailCrawl(source, store, project_id, ctx, now, guard=guard)
        try:
            out = crawl.run(ids, fail_fast=False)
        except sync_core.Fenced:
            return {"status": "error", "error": "fenced", "tried": ids}
        except AccAuthExpired:
            return {"status": "error", "error": "acc_disconnected", "tried": ids}
        except SourceError as e:
            return {"status": "error", "error": _source_error_code(e), "tried": ids}
        failed.update(crawl.failed_ids)
        failed.difference_update(set(ids) - set(crawl.failed_ids))
        n = len(ids)
        status = "ok"
        error = None
        if n >= BATCH_FAIL_MIN and out["detail_failed"] * 2 > n:
            status, error = "error", DETAIL_FAILING
        return {"status": status, "error": error, "counts": out, "warnings": [],
                "tried": ids}

    loop = sync_core.batch_loop(
        due, run_batch, batch=batch, yield_seconds=yield_seconds, lock_factory=lock_factory,
        sleep=sleep, max_batches=sync_core.BATCH_LOOP_MAX if max_batches is None
        else max_batches, with_lock=True)
    status, error = loop["status"], loop.get("error")
    counts = dict(loop.get("counts") or {})
    remaining = set(due())
    complete = _maybe_detail_complete(store, project_id, now) if status != "skipped" else False
    if status in ("ok", "warning", "incomplete") and error != "locked":
        untried = remaining - failed
        if untried:
            status = "incomplete"
        elif remaining:
            status = "warning"
            warnings.append(f"detail_failing_items:{len(remaining)}")
        else:
            status = "ok"
    counts["detail_pending"] = len(remaining)
    return {"status": status, "error": error, "counts": counts,
            "warnings": warnings + list(loop.get("warnings") or []),
            "batches": loop.get("batches", 0), "pending": len(remaining),
            "detailComplete": complete}


def first_detail_crawl(source, store, project_id: str, *, expect_platform,
                       now: Callable[[], datetime] = sync_core._utcnow,
                       sleep: Callable[[float], None] = time.sleep,
                       lock_wait: float | None = None) -> dict | None:
    """The uncapped first detail crawl: runs only while `detail_complete_at` is null and at
    most once per Pacific day (`uncapped_detail_on` written before the first batch, whatever
    the outcome). Batches of 25, the submittal lock released for 3 s between them (so
    settings saves and refreshes get in). The caller (coordinator, Task 7) runs it after a
    full run that ended ok / warning, with the run's lock released. None when not due."""
    state = store.get_sync_state(project_id, "full", item_kind=KIND) or {}
    if state.get("detail_complete_at") is not None:
        return None
    today = pacific_date(now())
    if state.get("uncapped_detail_on") == today:
        return None
    store.set_submittal_detail_state(project_id, uncapped_detail_on=today)
    lock_wait = FIRST_CRAWL_LOCK_WAIT_SECONDS if lock_wait is None else lock_wait
    return backfill_submittal_details(source, store, project_id,
                                      expect_platform=expect_platform,
                                      batch=FIRST_CRAWL_BATCH,
                                      yield_seconds=FIRST_CRAWL_YIELD_SECONDS, now=now,
                                      sleep=sleep, lock_wait=lock_wait)


# ---------------------------------------------------------------- CLI

class CliRefused(Exception):
    """Exit 2: unknown project, submittals not enabled, or no submittals at the source."""


def _open(project_id: str):
    """(store, pool, make_source) for the CLI: the migrated store on its own small pool and a
    factory of the project's source `(source, platform)`. Tests replace it."""
    from backend.pg_store import open_store
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    store, pool = open_store(settings)

    def make_source():
        from backend.acc.client import AccClient
        from backend.acc.submittals import AccSubmittalSource

        project = store.get_project(project_id) or {}
        platform = (project.get("connector_settings") or {}).get("project_id")
        return AccSubmittalSource(AccClient(settings, store, project_id, platform)), platform

    return store, pool, make_source


def _check_project(store, project_id: str) -> None:
    project = store.get_project(project_id)
    if project is None:
        raise CliRefused(f"project {project_id!r} not found")
    if KIND not in item_kinds.enabled_kinds(project):
        raise CliRefused(f"submittals are not enabled for project {project_id!r}")


def _exit_code(result: dict) -> int:
    status = result.get("status")
    if status in ("ok", "warning"):
        return 0
    if status == "error" and result.get("error") == SUBMITTALS_UNAVAILABLE:
        return 2
    return 1


def main(argv: list[str] | None = None) -> int:
    from backend.acc import submittals as acc_submittals

    parser = argparse.ArgumentParser(prog="python -m backend.sync_submittals",
                                     description="Sync submittals into Postgres.")
    parser.add_argument("--project", required=True, help="the project id")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--every", type=float, default=None, metavar="SECONDS",
                        help="repeat forever with this pause; errors are logged, never fatal")
    parser.add_argument("--backfill-detail", action="store_true",
                        help="one-off: read every submittal's review rounds whose stored copy "
                             "is not current, in batches under the submittal sync lock")
    parser.add_argument("--batch", type=int, default=None, metavar="N",
                        help=f"backfill: items per lock hold (default {BACKFILL_BATCH})")
    parser.add_argument("--yield-seconds", type=float, default=None, metavar="SECONDS",
                        help="backfill: pause with the lock released between batches "
                             f"(default {BACKFILL_YIELD_SECONDS:g})")
    parser.epilog = ("Exit 0 ok / warning; 1 skipped, still pending (run it again: it "
                     "resumes) or an error; 2 unknown project, submittals not enabled, or "
                     "no submittals at the source.")
    args = parser.parse_args(argv)
    if (args.batch is not None or args.yield_seconds is not None) and not args.backfill_detail:
        parser.error("--batch / --yield-seconds only with --backfill-detail")
    if args.batch is not None and args.batch < 1:
        parser.error("--batch must be >= 1")
    if args.yield_seconds is not None and args.yield_seconds < 0:
        parser.error("--yield-seconds must be >= 0")
    if args.backfill_detail and (args.mode or args.every is not None):
        parser.error("--backfill-detail takes no --mode / --every")
    if not args.backfill_detail and not args.mode:
        parser.error("--mode is required")
    if args.every is not None and args.every <= 0:
        parser.error("--every must be > 0")

    acc_submittals.set_process_rate(acc_submittals.CLI_PER_MINUTE)
    store, pool, make_source = _open(args.project)
    try:
        try:
            _check_project(store, args.project)
        except CliRefused as e:
            print(str(e), file=sys.stderr, flush=True)
            return 2
        if args.backfill_detail:
            source, platform = make_source()
            result = backfill_submittal_details(
                source, store, args.project, expect_platform=platform,
                batch=BACKFILL_BATCH if args.batch is None else args.batch,
                yield_seconds=(BACKFILL_YIELD_SECONDS if args.yield_seconds is None
                               else args.yield_seconds))
            print(json.dumps(result, default=str), flush=True)
            code = _exit_code(result)
            if code:
                print(f"submittal detail backfill {result['status']} "
                      f"({result.get('error') or 'not finished'}): {result.get('pending')} "
                      "still pending; run it again later", file=sys.stderr, flush=True)
            return code
        source = platform = None
        while True:
            try:
                if source is None:
                    source, platform = make_source()
                result = run_submittal_sync(source, store, args.project, args.mode,
                                            expect_platform=platform, trigger="cli",
                                            profile="manual")
            except Exception as e:  # noqa: BLE001 - e.g. DB unreachable; the loop survives
                logger.exception("submittal sync %s failed", args.mode)
                result = sync_core.result("error", args.mode,
                                          error=error_text(e, limit=500))
            print(json.dumps(result, default=str), flush=True)
            if result.get("error") == PLATFORM_PICK_CHANGED:
                source = None  # rebuild the client next time
            if args.every is None:
                return _exit_code(result)
            time.sleep(args.every)
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
