"""View service: builds increment views from the store only (never calls ACC).

Rows are classified at read time; shared Accept/Reject decisions are applied first
("decision-first bucketing"), then the query filter, newState, field picking and sorting.

Every project serves saved views (conditions mode; the legacy and shadow modes are retired):
scope rows -> base filter (decision-first on the view's decisions) -> view filter -> saved
query -> `q`; the old by-name routes alias to the shared view of that id or name.

Per document kind (`ViewService(kind=...)`, `item_kinds`; default "rfi"): one shared path
builds every kind's groups, decisions and caches. For RFIs every store call is today's (same
names, same arguments: `rfi_versions(pid)`, `view_rows(pid, group)`, `view_generation(pid)`,
`sync_health(pid)`, ...); another kind reads through the kind-addressed `item_*` methods with
its kind. Submittal rows (`SubmittalRow`) are evaluated on `submittal_rows.engine_data` (record
+ derived values + resolved names), built as table rows by `submittal_rows.build_row`, and
their decision signatures carry `submittal_rules.signature_suffix(revision)` (a new review
round makes a decision stale). Process caches keep every kind of a project apart, and
forgetting a project's generation forgets every kind of it.
"""
from __future__ import annotations

import gc
import hashlib
import logging
import math
import operator
import re
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass
from dataclasses import replace as dc_replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend import (highlights, inc3_log, item_kinds, memtrim, nya_ball, nya_parties, obs, people_tally,
                     review_time, rfi_rounds, submittal_parties, submittal_revisions,
                     submittal_rows, submittal_rules)
from backend.internal_columns import NOTES_PREVIEW, parse_key, split_fields
from backend.internal_overlay import overlay
from backend.attachments import display_files
from backend.activity import received_fallback
from backend.catalog import Catalog, load_catalog
from backend.conditions import project as cproject
from backend.conditions.engine import Compiled, CompiledBase, compile_base
from backend.conditions.engine import compile as compile_condition
from backend.conditions.fields import PT, with_value_lists
from backend.conditions.history import received_value
from backend.conditions.model import CompileError, ConditionContext
from backend.conditions.presets import base_has_review, column_keys
from backend.conditions.tags import parse_view_increment
from backend.errors import Conflict, NotFound
from backend.history import activity_timeline, comment_list, replace_mentions
from backend.fields import (
    ROW_META,
    flatten_custom_attributes,
    matches_query,
    parse_query,
    pick_fields,
    search_text,
    strip_increment_terms,
)
from backend.rfi_columns import parse_ts
from backend.acc.fields import STATUS_OPTIONS
from backend.store import (GROUP_CLOSED, GROUP_KEYS, PREWARM_RECENT_KEY,
                           STALE_INCREMENTAL_SECONDS, VIEW_GROUPS, StoredRfi, SubmittalRow,
                           ViewDecision, check_rfi_number, fold_name, split_generation)

log = logging.getLogger(__name__)

RFI = item_kinds.RFI
_KINDS = len(item_kinds.ALL_KINDS)


def kind_text(text: str, kind: str) -> str:
    """A shared message written for RFIs in the words of `kind` ("RFIs" -> "submittals",
    "RFI" -> "Submittal"); RFI text unchanged."""
    if kind == RFI:
        return text
    sp = item_kinds.spec(kind)
    return text.replace("RFIs", sp.noun_plural.lower()).replace("RFI", sp.noun)


def _count_noun(n: int, kind: str) -> str:
    """"1 submittal" / "3 submittals" (RFI: "RFI" / "RFIs")."""
    sp = item_kinds.spec(kind)
    noun = sp.noun if n == 1 else sp.noun_plural
    return f"{n} {noun if kind == RFI else noun.lower()}"

# a hit / incremental view-group build under this logs at DEBUG (full and slow ones at INFO)
SLOW_VIEW_BUILD_MS = 2000.0

_STATUS_WORDS = dict(STATUS_OPTIONS)  # ACC status code -> the words the app shows


def status_words(code) -> str:
    """An ACC status code in the app's words ("openRev1" -> "Open (Rev. 1)"); an unknown code
    as plain words ("someNewState" -> "Some new state"), like the frontend's statusLabel."""
    code = str(code or "").strip()
    if code in _STATUS_WORDS:
        return _STATUS_WORDS[code]
    words = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", code.replace("_", " ")).strip().lower()
    return words[:1].upper() + words[1:]

BUCKETS = ("items", "review", "rejected")

WARN_DISCONNECTED = "ACC disconnected — ask an admin"
WARN_NO_TYPES = "RFI types not synced yet"
WARN_STALE = "Sync is stale — data may be out of date"
WARN_FILTER_SKIPPED = "This view's filter could not be applied — showing all RFIs in scope"
WARN_BASE_SKIPPED = "This view's review rules could not be applied — showing all RFIs in scope"
WARN_SCOPE_UPDATING = "RFI list is being updated for a new scope"
WARN_SCOPE_BROKEN = "The project scope could not be applied — showing the last saved list"
WARN_GROUPS_UPDATING = "RFI groups are being updated for a new received rule"
WARN_GROUPS_BROKEN = ("The received rule could not be applied — showing the last saved "
                      "groups")
# another kind's groups while NYA's parties changed and the items are not re-derived yet
WARN_PARTIES_UPDATING = "{noun} groups are being updated for new NYA parties"
DEFAULT_GROUP = "with_nya"
_GROUP_KEY_OF = {g: k for k, g in VIEW_GROUPS.items()}  # stored view_group -> its key

NEW_WINDOW = timedelta(hours=24)

# Derived fields computed only when requested (`fields`); they need per-RFI derived data.
RECEIVED_FIELD = "receivedByNyaAt"
INC3_LOG_FIELD = "inc3Log"
# NYA's first response at/after "Received by NYA" (`inc3_log.first_response_at`); a table
# column only, never a condition field (`acc.fields.VIEW_ONLY_KEYS`)
RESPONDED_FIELD = "respondedByNyaAt"
# "NYA due (calculated)" = Received by NYA (Pacific date) + the project's RFI review time
# (`review_time`); a table column only (`acc.fields.VIEW_ONLY_KEYS`), computed only when
# named in `fields` (never for "*")
NYA_REVIEW_FIELD = "nyaReviewDue"
# "Back with NYA since" (`nya_ball.back_with_nya_since`): selectable like the NYA date
# columns; every row back with NYA also carries the `_backWithNya` marker, whatever `fields`
BACK_FIELD = "backWithNyaSince"
# compiled view plans + scope tests of `listed_in_view` (per service, small LRU)
LISTED_PLANS_MAX = 16
ITEM_NUMBER_MAX = 100  # a typed submittal number (`find_items`)


def expand_rounds(rfi: StoredRfi) -> list[StoredRfi]:
    """The table rows of one stored RFI (review rounds, `rfi_rounds`): the RFI itself when it
    has no stored rounds or `RFI_ROUNDS` is off (today's row, unchanged); else one row per round
    with its own NYA mark (`rfi_rounds.listed_rounds`), each a copy carrying its
    `rfi_rounds.RoundView` (`round_view`). The current round keeps the RFI's data, group and
    ACC update time; an earlier round reads `rfi_rounds.overlay_data` ("Earlier round", the open
    round's ACC fields blank), group 3 "Closed", no ACC update time, "joined" = its own mark.
    No round marked yet (a pass still to run): the RFI's own row, never hidden."""
    if not rfi.rounds or not rfi_rounds.enabled():
        return [rfi]
    rid = rfi.data.get("id")
    if not rid or rfi_rounds.SEP in str(rid):
        return [rfi]
    listed = rfi_rounds.listed_rounds(str(rid), rfi.rounds)
    if not listed:
        return [rfi]
    marked = rfi.nya_first_seen_at is not None
    out = []
    for v in listed:
        v = dc_replace(v, rfi_data=rfi.data)
        mark = v.mark if marked else None
        if v.is_current:
            out.append(dc_replace(rfi, nya_first_seen_at=mark, round_view=v))
        else:
            out.append(dc_replace(
                rfi, data=rfi_rounds.overlay_data(rfi.data),
                view_group=GROUP_CLOSED if rfi.view_group is not None else None,
                nya_first_seen_at=mark, became_candidate_at=v.mark, acc_updated_at=None,
                round_view=v))
    return out


def _listed_round_rows(rows) -> list[StoredRfi]:
    """`rows` (listed RFIs: marked, grouped, not ignored) as table rows (`expand_rounds`):
    each round row with its own mark and group."""
    out = []
    for r in rows:
        if not r.rounds:
            out.append(r)
            continue
        out.extend(x for x in expand_rounds(r)
                   if x.nya_first_seen_at is not None and x.view_group is not None)
    return out


def round_row(rfi: StoredRfi | None, key: str) -> StoredRfi | None:
    """The table row of `key` (`rfi_rounds.row_key`) of a stored RFI (`expand_rounds`): the
    RFI itself for its bare id when it lists one row, a round row by its key, else None (a
    round key with `RFI_ROUNDS` off, an unknown round, or a round NYA took no part in)."""
    if rfi is None:
        return None
    for x in expand_rounds(rfi):
        got = x.round_view.key if x.round_view is not None else x.data.get("id")
        if got == key:
            return x
    return None


class LiveRowsCache:
    """Every live RFI's data per (store, project) at one data version, for the most recently
    used `max_projects` projects process-wide (LRU; the full list of a big project is large,
    so only a couple are kept). A miss loads once per project: concurrent misses wait for the
    one load (per-project lock). Callers never mutate the rows."""

    def __init__(self, max_projects: int = 2):
        self.max_projects = max_projects
        self._mu = threading.Lock()
        self._items: OrderedDict[tuple, tuple[str, list[dict]]] = OrderedDict()
        self._loading: dict[tuple, threading.Lock] = {}
        # keyed by the store's id: the store is kept alive while its rows are cached, so the
        # id is never reused by another store meanwhile
        self._stores: dict[tuple, Any] = {}

    def _hit(self, key: tuple, version: str) -> list[dict] | None:
        got = self._items.get(key)
        if got is None or got[0] != version:
            return None
        self._items.move_to_end(key)
        return got[1]

    def get(self, store, project_id: str, version: str,
            load: Callable[[], list[dict]]) -> list[dict]:
        key = (id(store), project_id)
        with self._mu:
            rows = self._hit(key, version)
            if rows is not None:
                return rows
            lock = self._loading.setdefault(key, threading.Lock())
        with lock:
            with self._mu:
                rows = self._hit(key, version)
                if rows is not None:
                    return rows
            try:
                rows = load()
            except BaseException:
                with self._mu:  # no rows: the next request loads again
                    if self._loading.get(key) is lock:
                        del self._loading[key]
                raise
            with self._mu:
                self._items[key] = (version, rows)
                self._stores[key] = store
                self._items.move_to_end(key)
                while len(self._items) > self.max_projects:
                    old, _ = self._items.popitem(last=False)
                    self._stores.pop(old, None)
                    held = self._loading.get(old)
                    if held is not None and not held.locked():
                        # a lock still held is a load in progress: kept, so a request for
                        # that project waits for it instead of starting a second load
                        del self._loading[old]
            return rows

    def clear(self) -> None:
        with self._mu:
            self._items.clear()
            self._stores.clear()
            self._loading.clear()


LIVE_ROWS_MAX_PROJECTS = 1  # was 2: one large project dominates memory (2026-12-08 alerts)
LIVE_ROWS = LiveRowsCache(LIVE_ROWS_MAX_PROJECTS)  # process-wide, shared by every ViewService


class _Snapshot:
    """Every live RFI row of one project (`Store.rfi_rows_versioned`) with its row version
    and `in_scope`, ids in byte order (as the store orders them). Never mutated once built;
    the rows (and their data) are shared with the next snapshot when unchanged."""

    __slots__ = ("versions", "rows", "in_scope", "order", "_rlisting")

    def __init__(self, got: dict[str, tuple[str, StoredRfi, bool]]):
        self.versions = {rid: v for rid, (v, _, _) in got.items()}
        self.rows = {rid: r for rid, (_, r, _) in got.items()}
        self.in_scope = frozenset(rid for rid, (_, _, sc) in got.items() if sc)
        self.order = sorted(got, key=lambda rid: rid.encode("utf-8"))
        self._fresh()

    def _fresh(self) -> None:
        """Per-snapshot derived state, reset on every new snapshot."""
        self._rlisting = None

    @classmethod
    def patched(cls, old: "_Snapshot", versions: dict[str, str],
                fetched: dict[str, tuple[str, Any, bool]], changed: list[str]) -> "_Snapshot":
        """The snapshot `cls(got)` of `RowSnapshotCache._refresh` builds from `old`, the
        current `versions` (no id `old` lacks), the re-read `changed` rows (`fetched`; a
        changed id not fetched is gone), without walking the unchanged rows: `old`'s maps
        are copied and patched, its order kept (filtered when rows are gone)."""
        vers, rows, scope = dict(old.versions), dict(old.rows), set(old.in_scope)
        gone = [rid for rid in old.versions if rid not in versions]
        for rid in changed:
            got = fetched.get(rid)
            if got is None:
                gone.append(rid)
                continue
            vers[rid], rows[rid], in_scope = got
            if in_scope:
                scope.add(rid)
            else:
                scope.discard(rid)
        for rid in gone:
            vers.pop(rid, None)
            rows.pop(rid, None)
            scope.discard(rid)
        snap = cls.__new__(cls)
        snap.versions, snap.rows, snap.in_scope = vers, rows, frozenset(scope)
        snap.order = [rid for rid in old.order if rid in rows] if gone else old.order
        snap._fresh()
        return snap

    def live_data(self) -> list[dict]:
        """`Store.list_rfis`: the data of every live row, id order."""
        return [self.rows[rid].data for rid in self.order]

    def _listed(self, r: StoredRfi, rid: str) -> bool:
        # `Store.view_rows`: in scope, NYA-marked, grouped, not ignored (live: every row here)
        return (rid in self.in_scope and r.nya_first_seen_at is not None
                and r.view_group is not None and not r.ignored)

    def _round_listing(self) -> tuple:
        """(RFI_ROUNDS on, `(row, group)` of every listed table row in order, row versions):
        an RFI with stored rounds lists its round rows (`expand_rounds`), each under its own
        group; the versions add each round key (its RFI's version). One pass per snapshot and
        switch state (two threads computing it at once store equal values)."""
        on = rfi_rounds.enabled()
        got = self._rlisting
        if got is None or got[0] != on:
            rows, listed, versions = self.rows, self._listed, self.versions
            listing: list[tuple[StoredRfi, int]] = []
            extra: dict[str, str] = {}
            for rid in self.order:
                r = rows[rid]
                if not listed(r, rid):
                    continue
                if not r.rounds or not on:
                    listing.append((r, r.view_group))
                    continue
                for x in _listed_round_rows((r,)):
                    listing.append((x, x.view_group))
                    if x.round_view is not None and x.round_view.key != rid:
                        extra[x.round_view.key] = versions[rid]
            got = self._rlisting = (on, listing, {**versions, **extra} if extra else versions)
        return got

    def view_rows(self, group: int | None) -> list[StoredRfi]:
        """`Store.view_rows(group)` from the snapshot (round rows: `_round_listing`)."""
        return [r for r, g in self._round_listing()[1] if group is None or g == group]

    def group_counts(self) -> dict[int, int]:
        """`Store.view_group_counts` from the snapshot (round rows counted)."""
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        for _, g in self._round_listing()[1]:
            if g in out:
                out[g] += 1
        return out

    def row_versions(self) -> dict[str, str]:
        """Row key -> version: `versions` plus each round row's key (its RFI's version)."""
        return self._round_listing()[2]


class _ItemSnapshot(_Snapshot):
    """`_Snapshot` of another kind's table rows (`Store.item_rows_versioned`: one
    `SubmittalRow` per revision, keyed by row key: the record without `source.raw` plus its
    derived values and the revision row's own); listed / grouped as `Store.item_view_rows`
    decides (the item's stored `in_scope`, the revision row's own mark, group and ignore
    rule)."""

    __slots__ = ("_listing",)

    def _fresh(self) -> None:
        super()._fresh()
        self._listing: list[tuple[SubmittalRow, int]] | None = None

    def row_versions(self) -> dict[str, str]:
        return self.versions

    def live_data(self) -> list[dict]:
        return [self.rows[rid].item.data for rid in self.order]

    def _listed(self, r: SubmittalRow, rid: str) -> bool:
        return (rid in self.in_scope and r.rev_nya_first_seen_at is not None
                and r.rev_view_group is not None and not r.rev_ignored)

    def _listed_rows(self) -> list[tuple[SubmittalRow, int]]:
        """`(row, group)` of every listed row in order: one pass per snapshot, shared by
        `view_rows` and `group_counts` (the snapshot never changes; two threads computing it
        at once store equal lists)."""
        listing = self._listing
        if listing is None:
            rows, listed = self.rows, self._listed
            listing = [(r, r.rev_view_group) for rid in self.order
                       for r in (rows[rid],) if listed(r, rid)]
            self._listing = listing
        return listing

    def view_rows(self, group: int | None) -> list[SubmittalRow]:
        return [r for r, g in self._listed_rows() if group is None or g == group]

    def group_counts(self) -> dict[int, int]:
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        for _, g in self._listed_rows():
            if g in out:
                out[g] += 1
        return out


def _versions(store, project_id: str, kind: str) -> dict[str, str]:
    """RFI: today's `rfi_versions(pid)`; another kind: `item_versions(pid, kind)`."""
    if kind == RFI:
        return store.rfi_versions(project_id)
    return store.item_versions(project_id, kind)


def _rows_versioned(store, project_id: str, kind: str, ids) -> dict:
    """RFI: today's `rfi_rows_versioned(pid, ids)`; another kind: `item_rows_versioned`."""
    if kind == RFI:
        return store.rfi_rows_versioned(project_id, ids)
    return store.item_rows_versioned(project_id, kind, ids)


def _kind_key(*parts, kind: str) -> tuple:
    """A cache key: `parts` for RFIs (today's key), `parts + (kind,)` for another kind."""
    return parts if kind == RFI else (*parts, kind)


class PartyFactsCache:
    """Per (cache store, project, kind): each live row's party facts
    (`submittal_rows.row_facts`) under its row version, so a context build after a change walks
    only the new or changed rows' parties (the names of 3,000 items' parties are ~100 ms to
    walk). The `max_projects` most recently used entries (LRU); rows gone from the snapshot are
    dropped."""

    def __init__(self, max_projects: int):
        self.max_projects = max_projects
        self._mu = threading.Lock()
        # key -> ({rid: (version, facts)}, the cache store kept alive: its id is never reused
        # while cached)
        self._items: OrderedDict[tuple, tuple[dict[str, tuple[str, frozenset]], Any]] =             OrderedDict()

    def facts(self, key_store, project_id: str, kind: str, snap: "_Snapshot") -> list:
        key = (id(key_store), project_id, kind)
        with self._mu:
            old = (self._items.get(key) or ({}, None))[0]
        out: dict[str, tuple[str, frozenset]] = {}
        # the revision rows of one item share its decoded parties (one read): walked once
        shared: dict[tuple[int, int], frozenset] = {}
        for rid in snap.order:
            version = snap.versions.get(rid)
            got = old.get(rid)
            if got is None or version is None or got[0] != version:
                row = snap.rows[rid]
                pair = (id(row.item), id(row.parties))
                facts = shared.get(pair)
                if facts is None:
                    facts = shared[pair] = submittal_rows.row_facts(row)
                got = (version, facts)
            out[rid] = got
        with self._mu:
            self._items[key] = (out, key_store)
            self._items.move_to_end(key)
            while len(self._items) > self.max_projects:
                self._items.popitem(last=False)
        return [f for _, f in out.values()]

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


class RowSnapshotCache:
    """The live rows of the `max_projects` most recently used projects process-wide (LRU),
    kept current incrementally: a refresh lists every live row's version (no payloads) and
    re-reads only the rows that are new or whose version moved, dropping deleted ones; a
    first load, or more than `full_share` of the rows changed, reads every row. A refresh
    runs only for a `token` (a value that moves with every write to RFI / derived rows: the
    rows part of `view_generation`, or the RFI data version) not seen since the last change;
    concurrent refreshes of one project wait for one (per-project lock). Keyed by the
    caller's cache store (its id; kept alive while cached), read through any store of the
    same database (e.g. the pre-warm store). A snapshot keeps only the latest
    `TOKENS_PER_NAMESPACE` tokens per namespace (a tuple token's first item, e.g. "gen" /
    "data"): tokens move with every write, so older ones never come back (bounded)."""

    TOKENS_PER_NAMESPACE = 2

    def __init__(self, max_projects: int = 2, full_share: float = 0.5, full_min: int = 500):
        self.max_projects = max_projects
        self.full_share = full_share
        self.full_min = full_min
        self._mu = threading.Lock()
        # key -> (snapshot, {namespace: latest tokens}, store kept alive)
        self._items: OrderedDict[tuple, tuple[_Snapshot, dict, Any]] = OrderedDict()
        self._locks: dict[tuple, threading.Lock] = {}
        self.reads = Counter()  # "full" / "partial" / "none" refreshes (tests, diagnostics)

    @staticmethod
    def _namespace(token):
        return token[0] if isinstance(token, tuple) and token else None

    def _hit(self, key: tuple, token) -> _Snapshot | None:
        got = self._items.get(key)
        if got is None or token not in got[1].get(self._namespace(token), ()):
            return None
        self._items.move_to_end(key)
        return got[0]

    def get(self, store, key_store, project_id: str, token, kind: str = RFI) -> _Snapshot:
        """`kind`: whose rows (one entry per project and kind; RFI keys are today's)."""
        key = _kind_key(id(key_store), project_id, kind=kind)
        with self._mu:
            snap = self._hit(key, token)
            if snap is not None:
                return snap
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            with self._mu:
                snap = self._hit(key, token)
                if snap is not None:
                    return snap
                got = self._items.get(key)
            old = got[0] if got is not None else None
            snap = self._refresh(store, project_id, old, kind)
            with self._mu:
                tokens = dict(got[1]) if got is not None and snap is old else {}
                ns = self._namespace(token)
                kept = [t for t in tokens.get(ns, ()) if t != token]
                tokens[ns] = (*kept[len(kept) - self.TOKENS_PER_NAMESPACE + 1:], token)
                self._items[key] = (snap, tokens, key_store)
                self._items.move_to_end(key)
                while len(self._items) > self.max_projects:
                    gone, _ = self._items.popitem(last=False)
                    held = self._locks.get(gone)
                    if held is not None and not held.locked():
                        del self._locks[gone]
            return snap

    def _refresh(self, store, project_id: str, old: _Snapshot | None,
                 kind: str = RFI) -> _Snapshot:
        snapshot = _Snapshot if kind == RFI else _ItemSnapshot
        if old is None:
            self.reads["full"] += 1
            return snapshot(_rows_versioned(store, project_id, kind, None))
        versions = _versions(store, project_id, kind)
        changed = [rid for rid, v in versions.items() if old.versions.get(rid) != v]
        if not changed and len(versions) == len(old.versions):
            self.reads["none"] += 1
            return old
        if len(changed) > max(self.full_min, self.full_share * len(versions)):
            self.reads["full"] += 1
            return snapshot(_rows_versioned(store, project_id, kind, None))
        self.reads["partial"] += 1
        fetched = _rows_versioned(store, project_id, kind, changed) if changed else {}
        if versions.keys() <= old.versions.keys():  # no row added: patch the old one
            return snapshot.patched(old, versions, fetched, changed)
        changed_set = set(changed)
        got: dict[str, tuple[str, StoredRfi, bool]] = {}
        for rid in versions:
            if rid in fetched:
                got[rid] = fetched[rid]
            elif rid in old.rows and rid not in changed_set:
                got[rid] = (old.versions[rid], old.rows[rid], rid in old.in_scope)
            # else: changed and gone (deleted) since the listing: dropped
        return snapshot(got)

    def stats(self) -> dict:
        """Projects held (diagnostics; no ids)."""
        with self._mu:
            return {"projects": len(self._items), "max": self.max_projects}

    def clear(self) -> None:
        with self._mu:
            self._items.clear()
            self._locks.clear()


# one entry per (project, kind): two projects with both kinds open never evict each other's
# RFI rows (LIVE_ROWS stays RFI-only: only the RFI conditions catalog reads it)
ROW_SNAPSHOTS_MAX = LIVE_ROWS_MAX_PROJECTS * _KINDS
ROW_SNAPSHOTS = RowSnapshotCache(ROW_SNAPSHOTS_MAX)  # process-wide
# each live submittal row's party facts per row version (`_kind_conditions_ctx`)
PARTY_FACTS = PartyFactsCache(ROW_SNAPSHOTS_MAX)


_MISS = object()


class _RowMemo:
    """One saved view's per-RFI build results (`_Placed`, or None = not listed) under one
    context key (`ViewService.memo_context`): rfi id -> (row key, result). A row key is the
    RFI's row version and its decision in the view; the result is reused only while both
    and the context are unchanged. Results are shared, never mutated. Concurrent builds of
    one view share the memo: writes (`put`, `put_many`, `prune`) hold its lock; `get` is
    one atomic dict read (the per-RFI hot path takes no lock)."""

    __slots__ = ("context", "entries", "_mu")

    def __init__(self, context: tuple):
        self.context = context
        self.entries: dict[str, tuple[tuple, Any]] = {}
        self._mu = threading.Lock()

    def get(self, rid: str, rkey: tuple):
        got = self.entries.get(rid)
        if got is None or got[0] != rkey:
            return _MISS
        return got[1]

    def put(self, rid: str, rkey: tuple, result) -> None:
        with self._mu:
            self.entries[rid] = (rkey, result)

    def put_many(self, items, live: dict | None = None) -> None:
        """`put` every (rid, row key, result) of `items`, then `prune(live)` (if given), under
        one lock."""
        with self._mu:
            entries = self.entries
            for rid, rkey, result in items:
                entries[rid] = (rkey, result)
            if live is not None:
                self._prune(live)

    def prune(self, live: dict) -> None:
        """Drop RFIs no longer live (deleted), once the memo holds clearly more than them."""
        with self._mu:
            self._prune(live)

    def _prune(self, live: dict) -> None:
        if len(self.entries) > 1.2 * len(live) + 50:
            for rid in [r for r in self.entries if r not in live]:
                self.entries.pop(rid, None)


class RowMemoCache:
    """`_RowMemo`s of the `max_items` most recently built (view, fields, ...) keys
    process-wide (LRU). A context change replaces the key's memo (everything re-evaluated)."""

    def __init__(self, max_items: int):
        self.max_items = max_items
        self._mu = threading.Lock()
        self._items: OrderedDict[tuple, tuple[_RowMemo, Any]] = OrderedDict()
        self.context_resets = 0  # a held memo replaced by a context change

    def get(self, key: tuple, context: tuple, store=None) -> _RowMemo:
        """`store`: whose id is in `key` (kept alive while its memo is held)."""
        with self._mu:
            got = self._items.get(key)
            if got is None or got[0].context != context:
                if got is not None:
                    self.context_resets += 1
                got = self._items[key] = (_RowMemo(context), store)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
            return got[0]

    def stats(self) -> dict:
        with self._mu:
            return {"size": len(self._items), "max": self.max_items,
                    "contextResets": self.context_resets}

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


# per-RFI results of the most recently built views (rows mostly shared with GROUP_CACHE's
# built groups; a big project's view is a few MB of rows)
# per (project, kind) views: a kind never evicts the other's; was 6 per kind (memory, 2026-12-08)
ROW_MEMO_MAX = 3 * _KINDS
ROW_MEMOS = RowMemoCache(ROW_MEMO_MAX)


class GenerationCache:
    """`Store.view_generation` per (cache store, project), reused for `ttl` seconds: a view
    request then costs no generation read. `forget(project)` (after this process's writes:
    a write route, a sync run) drops it, so this process reads its own writes at once;
    another process's write (the sync CLI) is seen within `ttl`. A read started before a
    `forget` (or `clear`) may predate that write: its value is returned but never cached
    (per-project epochs, moved by `forget`; `clear` moves every one).

    Per document kind (`kind`): RFI reads `read(store, pid)` (today's
    `store.view_generation(pid)`, no kind argument) under today's key; another kind reads
    `read_kind(store, pid, kind)` under its own key. The epochs stay per project and
    `forget(pid)` drops every kind of the project, so a write forgotten by the bare project
    id is read back for every kind."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 read: Callable[[Any, str], str] | None = None,
                 read_kind: Callable[[Any, str, str], str] | None = None):
        self._mu = threading.Lock()
        self._read = read or (lambda store, project_id: store.view_generation(project_id))
        self._read_kind = read_kind or (
            lambda store, project_id, kind: store.view_generation(project_id, kind))
        self._items: dict[tuple, tuple[str, float, Any]] = {}  # (gen, at, store kept alive)
        self._clock = clock
        self._epochs: dict[str, int] = {}  # project -> forgets so far (a few ints per project)
        self._cleared = 0

    def _load(self, store, project_id: str, kind: str) -> str:
        if kind == RFI:
            return self._read(store, project_id)
        return self._read_kind(store, project_id, kind)

    def get(self, key_store, store, project_id: str, ttl: float, kind: str = RFI) -> str:
        if ttl <= 0:
            return self._load(store, project_id, kind)
        key = _kind_key(id(key_store), project_id, kind=kind)
        now = self._clock()
        with self._mu:
            got = self._items.get(key)
            if got is not None and now - got[1] < ttl:
                return got[0]
            epoch = (self._cleared, self._epochs.get(project_id, 0))
        gen = self._load(store, project_id, kind)
        with self._mu:
            if epoch == (self._cleared, self._epochs.get(project_id, 0)):
                self._items[key] = (gen, now, key_store)  # stamped before the read
        return gen

    def forget(self, project_id: str) -> None:
        with self._mu:
            self._epochs[project_id] = self._epochs.get(project_id, 0) + 1
            for key in [k for k in self._items if k[1] == project_id]:
                del self._items[key]

    def clear(self) -> None:
        with self._mu:
            self._cleared += 1
            self._items.clear()


GENERATIONS = GenerationCache()
# `Store.internal_stamp` (NYA column values; no view input) the same way: one scan of the
# project's values is ~20 ms on 6.5k RFIs x 6 columns, read on every rows request with `nya:`
# keys and every `views/refresh`; forgotten on this process's own internal writes
# (`forget_internal_stamp`)
INTERNAL_STAMPS = GenerationCache(
    read=lambda store, project_id: store.internal_stamp(project_id),
    read_kind=lambda store, project_id, kind: store.internal_stamp(project_id, kind))
GENERATION_TTL_SECONDS = 1.0  # ProjectRegistry's services (tests build services without it)


def forget_internal_stamp(project_id: str) -> None:
    """This process wrote NYA columns or values: its next stamp read is fresh."""
    INTERNAL_STAMPS.forget(project_id)


def forget_generation(project_id: str) -> None:
    """This process wrote to the project's view inputs: its next view request reads the
    generation again (`GenerationCache.forget`)."""
    GENERATIONS.forget(project_id)


class _HealthCache:
    """`Store.view_health` per (cache store, project, view generation), the most recent
    `max_items` (it is a whole-project aggregate; it changes only with the generation). Only
    the latest generation is ever read again, so a put drops the entries of the same (cache
    store, project) under another generation: at most one entry per (cache store, project).
    `max_items` is `max(16, 2 x projects)` (`size_for`, set by the registry), so an overview
    over every project never evicts the entries managers' notices use. One load per key at a
    time: concurrent callers of a missing key wait for the first one's load."""

    MIN_ITEMS = 16

    def __init__(self, max_items: int = MIN_ITEMS):
        self.max_items = max_items
        self._mu = threading.Lock()
        self._items: OrderedDict[tuple, tuple[dict, Any]] = OrderedDict()
        self._loading: dict[tuple, threading.Lock] = {}  # key -> its one load in flight
        self.loads = 0  # tests / diagnostics

    def _hit(self, key: tuple):
        """Caller holds `_mu`."""
        got = self._items.get(key)
        if got is None:
            return None
        self._items.move_to_end(key)
        return got

    def get(self, key: tuple, load: Callable[[], dict], store=None) -> dict:
        """`store`: whose id is in `key` (kept alive while its entry is held)."""
        with self._mu:
            got = self._hit(key)
            if got is not None:
                return got[0]
            flight = self._loading.setdefault(key, threading.Lock())
        with flight:  # single flight: the others wait here, then find the entry
            with self._mu:
                got = self._hit(key)
                if got is not None:
                    return got[0]
            try:
                self.loads += 1
                value = load()
                self._put(key, value, store)
            finally:
                with self._mu:
                    if self._loading.get(key) is flight:
                        del self._loading[key]
        return value

    def _put(self, key: tuple, value: dict, store) -> None:
        with self._mu:
            for old in [k for k in self._items
                        if k[:2] == key[:2] and k != key]:
                del self._items[old]  # an older generation of the same project
            self._items[key] = (value, store)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def size_for(self, projects: int) -> None:
        """Hold `max(16, 2 x projects)` entries."""
        with self._mu:
            self.max_items = max(self.MIN_ITEMS, 2 * int(projects))

    def stats(self) -> dict:
        with self._mu:
            return {"size": len(self._items), "max": self.max_items}

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


HEALTH_CACHE = _HealthCache()
# `Store.rfi_rounds_health` (the group payload's `roundsUnconfirmed`, every viewer), the same
# way per (cache store, project, view generation)
ROUNDS_HEALTH_CACHE = _HealthCache()
# "RFIs in no view" (`ViewService.unlisted_rfis`), per (cache store, project, generation,
# Pacific date); sized with HEALTH_CACHE (`ProjectRegistry.syncable`)
UNLISTED_CACHE = _HealthCache()
# per project: rfi id -> (row key, listed by some shared view), reused across generations
# while the context part is unchanged, so a decision or a sync re-evaluates only the changed
# RFIs (`ViewService._unlisted`); sized with HEALTH_CACHE
UNLISTED_MEMOS = RowMemoCache(_HealthCache.MIN_ITEMS)
UNLISTED_LIST_MAX = 200  # RFIs listed by number; `count` is always the exact total


def size_coverage_caches(projects: int) -> None:
    """One coverage entry (counts, unlisted RFIs and their memo) per project and cache store:
    every project fits (`max(16, 2 x projects)`)."""
    HEALTH_CACHE.size_for(projects)
    ROUNDS_HEALTH_CACHE.size_for(projects)
    UNLISTED_CACHE.size_for(projects)
    UNLISTED_MEMOS.max_items = max(_HealthCache.MIN_ITEMS, 2 * int(projects))


# Another kind's coverage counts read crawl bookkeeping (detail / file errors, reads and
# signatures in `submittal_crawl`), which no generation covers: an entry is reused at most this
# long, so a new failure (or a recovery) shows within it even when no view input changed.
ITEM_HEALTH_TTL_SECONDS = 30.0
# (cache, pid, kind) -> (gen, started, entry number)
_ITEM_HEALTH_STAMPS: dict[tuple, tuple[str, float, int]] = {}
_ITEM_HEALTH_MU = threading.Lock()
_ITEM_HEALTH_SERIAL = [0]


def _item_health_stamp(cache_store, project_id: str, kind: str, gen: str) -> int:
    """The number of the current entry of (cache store, project, kind) at `gen`: kept while
    `gen` is unchanged and the entry is younger than ITEM_HEALTH_TTL_SECONDS, else a new one."""
    key = (id(cache_store), project_id, kind)
    now = time.monotonic()
    with _ITEM_HEALTH_MU:
        hit = _ITEM_HEALTH_STAMPS.get(key)
        if hit is not None and hit[0] == gen and now - hit[1] < ITEM_HEALTH_TTL_SECONDS:
            return hit[2]
        if len(_ITEM_HEALTH_STAMPS) > 4096:  # bounded: stale keys of rebuilt stores
            _ITEM_HEALTH_STAMPS.clear()
        _ITEM_HEALTH_SERIAL[0] += 1
        _ITEM_HEALTH_STAMPS[key] = (gen, now, _ITEM_HEALTH_SERIAL[0])
        return _ITEM_HEALTH_SERIAL[0]


def coverage_counts(store, cache_store, project_id: str, *, generation_ttl: float,
                    gen: str | None = None, kind: str = RFI) -> dict:
    """`Store.view_health(project_id)` (coverage counts), once per view generation: the entry
    `ViewService` reads for its notices (`HEALTH_CACHE`, keyed by (id(cache_store), project,
    generation)), so the admin portal and managers' requests share one read. `gen`: the
    generation the caller already read (None = `GENERATIONS`, reused `generation_ttl` s);
    `store`: the store the counts are read through. No ViewService, no runtime build. A copy.
    Another `kind`: `Store.item_health(project_id, kind)` under the kind's generation, keyed
    by (id(cache_store), (project, kind), generation), so the kinds of one project never
    replace each other's entry (the cache keeps one generation per first two key parts); its
    entry is also renewed every ITEM_HEALTH_TTL_SECONDS (its crawl inputs are outside the
    generation)."""
    if gen is None:
        gen = GENERATIONS.get(cache_store, store, project_id, generation_ttl, kind=kind)
    if kind == RFI:
        return dict(HEALTH_CACHE.get((id(cache_store), project_id, gen),
                                     lambda: store.view_health(project_id), cache_store))
    since = _item_health_stamp(cache_store, project_id, kind, gen)
    return dict(HEALTH_CACHE.get((id(cache_store), (project_id, kind), (gen, since)),
                                 lambda: store.item_health(project_id, kind), cache_store))


@dataclass
class _Placed:
    """One listed RFI of a built group: its search text (lower case, for `q`), the inputs of
    the per-user `newState` (created, became candidate, first seen, ACC updated), its bucket
    and its row as built with `newState` None."""
    hay: str
    when: tuple
    bucket: str
    row: dict
    order: Any = None  # another kind's sort key (RFIs sort on the row's RFI number)


_PLACED_ORDER = operator.attrgetter("order")


@dataclass(frozen=True, slots=True)
class GroupItems:
    """`ViewService.group_items`: the group's listed RFIs (`people_tally.TallyItem`), how the
    group was found (hit | incremental | full), its warnings and the state context."""
    items: list
    built: str
    warnings: list[str]
    ball: Any = None  # `people_tally.Ball`: the NYA accounts and conditions_since of the build


@dataclass
class _GroupResult:
    """A saved view's group before per-user state (`newState`, "new"/"updated" counts) and the
    request's `q`: every listed row, sorted per bucket, plus what the payload needs from the
    build. Shared between requests: never mutated."""
    placed: list[_Placed]
    pending: int
    warnings: list[str]
    counts_by_group: dict[int, int] | None
    in_scope: int
    ctx: dict
    evaluated: int = 0  # RFIs classified / built by this build
    reused: int = 0     # RFIs taken from the per-RFI memo (`_RowMemo`)


class _Flight:
    """One key's build(s) in progress: `done` is set when a result is cached or every build
    of it ended (failed); `fallback` = the one extra build a timed-out waiter may start."""

    def __init__(self):
        self.done = threading.Event()
        self.builders = 1
        self.fallback = False


class GroupResultCache:
    """Built group results (`_GroupResult`) per (store, project, view, group, fields, view
    generation, ...), the `GROUP_CACHE_MAX` most recently used process-wide (LRU). The key
    holds `Store.view_generation`, so any write to a view input is a miss; the store is kept
    alive while its results are cached (its id is part of the key).

    Single flight per key (`claim` / `release`): at most the first build plus one fallback
    (`take_fallback`) run at a time; everyone else waits on the flight's `done`."""

    def __init__(self, max_items: int):
        self.max_items = max_items
        self._mu = threading.Lock()
        self._items: OrderedDict[tuple, tuple[Any, _GroupResult]] = OrderedDict()
        self._building: dict[tuple, _Flight] = {}
        # diagnostics (admin portal), counted under `_mu`
        self.hits = self.misses = self.waits = self.fallbacks = self.evictions = 0

    def claim(self, key: tuple) -> tuple[_Flight, bool]:
        """(flight, True) = the caller builds `key` and must `release` it; (flight, False) =
        another thread is building it (wait on `flight.done`, then `get`)."""
        with self._mu:
            fl = self._building.get(key)
            if fl is not None:
                self.waits += 1
                return fl, False
            fl = self._building[key] = _Flight()
            return fl, True

    def take_fallback(self, key: tuple, flight: _Flight) -> bool:
        """True for the first waiter that gives up on `flight`'s build: it builds too (and
        must `release`); everyone else keeps waiting (no stampede of duplicate builds)."""
        with self._mu:
            if self._building.get(key) is not flight or flight.fallback:
                return False
            self.fallbacks += 1
            flight.fallback = True
            flight.builders += 1
            return True

    def release(self, key: tuple, flight: _Flight) -> None:
        with self._mu:
            flight.builders -= 1
            if flight.builders > 0:
                return
            if self._building.get(key) is flight:
                del self._building[key]
        flight.done.set()

    def building(self, key: tuple) -> bool:
        with self._mu:
            return key in self._building

    def get(self, key: tuple) -> _GroupResult | None:
        with self._mu:
            got = self._items.get(key)
            if got is None:
                self.misses += 1
                return None
            self.hits += 1
            self._items.move_to_end(key)
            return got[1]

    def put(self, key: tuple, store, result: _GroupResult) -> None:
        with self._mu:
            self._items[key] = (store, result)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
                self.evictions += 1
            fl = self._building.get(key)
        if fl is not None:
            fl.done.set()  # waiters take the result now (a fallback may still be running)

    def stats(self) -> dict:
        """Counters since start, and the groups held per project (key[1]; no view ids)."""
        with self._mu:
            by_project: dict[str, int] = {}
            for key in self._items:
                by_project[key[1]] = by_project.get(key[1], 0) + 1
            return {"size": len(self._items), "max": self.max_items, "hits": self.hits,
                    "misses": self.misses, "waits": self.waits, "fallbacks": self.fallbacks,
                    "evictions": self.evictions, "building": len(self._building),
                    "byProject": by_project}

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


class _ForegroundBuilds:
    """Process-wide count of group builds running for requests; the pre-warm waits for it to
    be 0 before each build it starts (it yields to users)."""

    def __init__(self):
        self._cv = threading.Condition()
        self.active = 0

    def __enter__(self):
        with self._cv:
            self.active += 1

    def __exit__(self, *exc):
        with self._cv:
            self.active -= 1
            if self.active == 0:
                self._cv.notify_all()

    def wait_idle(self, timeout: float) -> bool:
        """True when no request build runs (within `timeout` seconds)."""
        with self._cv:
            return self._cv.wait_for(lambda: self.active == 0, timeout)


class _GcPause:
    """Cyclic GC off while any group build (or the request context build before it, which
    reads the row snapshot) runs (process-wide, nesting/thread safe), back
    on (if it was on) when the last ends. A build decodes thousands of stored RFI payloads
    that live only for the build: with the collector on they survive young collections,
    count toward a full collection and set one off over the whole heap (~0.1 s on a big
    project, every second build or so). Paused, they are freed by reference counting; the
    few cyclic leftovers wait for the next collection after the build."""

    def __init__(self, max_pause: float = 5.0, clock=time.monotonic, collect=gc.collect):
        self._mu = threading.Lock()
        self._depth = 0
        self._resume = False
        self._since = 0.0
        self.max_pause = max_pause  # overlapping builds never keep cyclic garbage longer
        self._clock = clock
        self._collect = collect

    def _bound(self) -> None:
        """Builds that overlap back to back would keep the collector off indefinitely
        (sync threads make real cycles meanwhile): once paused longer than `max_pause`,
        run a young-generation collection (cheap: it skips the long-lived heap that makes a
        full collection slow) and restart the clock. Caller holds `_mu`."""
        if self._resume and self._depth > 0 and self._clock() - self._since > self.max_pause:
            self._collect(1)
            self._since = self._clock()

    def __enter__(self):
        with self._mu:
            if self._depth == 0:
                self._resume = gc.isenabled()
                gc.disable()
                self._since = self._clock()
            self._depth += 1
            self._bound()

    def __exit__(self, *exc):
        with self._mu:
            self._depth -= 1
            if self._depth == 0 and self._resume:
                gc.enable()
            else:
                self._bound()


GC_PAUSE = _GcPause()

# a closed group of a big project is a few MB of rows; per kind, so one kind's groups never
# push the other's out
GROUP_CACHE_MAX = 6 * _KINDS  # was 12 per kind (memory, 2026-12-08)
GROUP_CACHE = GroupResultCache(GROUP_CACHE_MAX)  # process-wide, shared by every ViewService
# A request whose group another thread (a pre-warm or another request) is building waits up
# to this long for it (a request budget: most builds are well under it; a big closed group
# from cold is ~1-3 s). Then the first waiter to time out builds it too (one fallback per
# flight, for a build that hangs or is slow); every other waiter keeps waiting for either
# build, up to GROUP_BUILD_WAIT_MAX_SECONDS per look, so a key is never built more than twice
# at once and a burst of requests never stampedes the database.
GROUP_BUILD_WAIT_SECONDS = 2.0
GROUP_BUILD_WAIT_MAX_SECONDS = 30.0
FOREGROUND_BUILDS = _ForegroundBuilds()

PREWARM_MAX_KEYS = GROUP_CACHE_MAX  # never pre-warms more than the cache holds
PREWARM_MAX_AGE_SECONDS = 3 * 3600  # only groups someone requested this recently
PREWARM_DEBOUNCE_SECONDS = 0.5  # after a sync run: a burst of kicks -> one pass, after it
PREWARM_WRITE_DEBOUNCE_SECONDS = 3.0  # after a write route (users clicking through decisions)
# before each pre-warm build: wait up to this long for request builds to end (then build)
PREWARM_YIELD_SECONDS = 10.0
# one pre-warm build at a time, process-wide (every project's pre-warm thread shares it)
PREWARM_BUILD_SLOT = threading.Lock()
# The recents are also kept in the project's config (`PREWARM_RECENT_KEY`, never a view input)
# so a restart (deploy, platform restart) pre-warms what people used, not just the entry point.
# Written off the request path: when a group is first remembered, and by each pass (times in
# whole minutes, so an unchanged list writes nothing).
PREWARM_PERSIST_VERSION = 1


@dataclass
class _Recent:
    """A recently requested group: what `ViewService.prewarm_group` needs to rebuild it.
    `user` is only used as the build uses it (private-view owner, admin-only warnings)."""
    service: Any  # the ViewService that served it last
    view_id: str
    user: Any
    fields: Any
    group: str
    saved_query: bool
    at: float  # monotonic
    wall: float = 0.0  # epoch seconds (kept across restarts)


@dataclass(frozen=True)
class _PrewarmUser:
    """Who an entry-point pre-warm builds for: nobody in particular (shared views only, no
    admin-only warnings), as most people opening the project see it."""
    oid: str = ""
    upn: str = ""
    name: str = "view pre-warm"
    is_admin: bool = False


def _recent_record(r: _Recent, landing: bool) -> dict:
    """One remembered group as stored in `PREWARM_RECENT_KEY` (JSON; time in whole minutes).
    `upn` only for the owner check of a private view; admin only as the cache key has it."""
    fields = list(r.fields) if isinstance(r.fields, (list, tuple)) else r.fields
    out = {"view": r.view_id, "group": r.group, "fields": fields,
           "admin": bool(getattr(r.user, "is_admin", False)),
           "upn": str(getattr(r.user, "upn", "") or ""),
           "savedQuery": bool(r.saved_query),
           "at": int(r.wall // 60) * 60, "landing": landing}
    kind = getattr(r.service, "kind", RFI)
    if kind != RFI:  # RFI records stay as before (a record without it reads as "rfi")
        out["kind"] = kind
    return out


def _record_kind(rec) -> str:
    """The document kind of a stored record (`"kind"`; none = "rfi", as records written before
    kinds existed)."""
    kind = rec.get("kind", RFI) if isinstance(rec, dict) else RFI
    return kind if kind in item_kinds.ALL_KINDS else RFI


def _parse_record(rec) -> tuple | None:
    """(view, group, fields, user, saved_query, at, landing) of a stored record;
    None when it is not one (an older or damaged value is ignored, never raised; the retired
    highlight-shadow field `shadow` of older records is ignored)."""
    if not isinstance(rec, dict):
        return None
    view, group, fields, at = rec.get("view"), rec.get("group"), rec.get("fields"), rec.get("at")
    if not isinstance(view, str) or group not in GROUP_KEYS:
        return None
    if not (fields is None or isinstance(fields, str)
            or (isinstance(fields, list) and all(isinstance(f, str) for f in fields))):
        return None
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    try:
        at = float(at)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(at):
        return None
    user = _PrewarmUser(upn=str(rec.get("upn") or ""), is_admin=bool(rec.get("admin")))
    return (view, group, fields, user, bool(rec.get("savedQuery", True)), at,
            bool(rec.get("landing")))


def _recent_key(project_id: str, view_id: str, group: str, fields, user,
                saved_query: bool, kind: str = RFI) -> tuple:
    fkey = tuple(fields) if isinstance(fields, list) else fields
    return _kind_key(project_id, view_id, group, fkey, bool(getattr(user, "is_admin", False)),
                     saved_query, kind=kind)


class GroupPrewarmer:
    """Rebuilds, after a write, the cached groups (`GROUP_CACHE`) that were requested recently,
    so the next request for them is warm. One per app (`ProjectRegistry.prewarm`).

    `note` records a served group (the `max_keys` most recent, process-wide); `kick(pid)`
    (after a sync run or a write route) starts one daemon thread per project, or marks the
    running one to start over (a burst of kicks -> one more pass). A pass waits until no kick
    came for `debounce` seconds (`write_debounce` after a write route), then rebuilds that
    project's recent groups, most recent first; a kick during a pass restarts it (at the new
    generation). A group already cached for the current generation costs a few reads; a
    build filed under an older generation is simply superseded (the cache key holds the
    generation). It never competes with users: one pre-warm build at a time process-wide
    (`PREWARM_BUILD_SLOT`, across projects), each started only once no request build runs
    (`FOREGROUND_BUILDS`, waited up to `PREWARM_YIELD_SECONDS`), a group someone else is
    building is skipped, and builds read through the service's own pre-warm store (its own
    small pool) when it has one. Failures are logged, never raised.

    Besides the recent groups, every pass also rebuilds the project's entry point, whatever
    its age and also right after a restart (nothing requested yet): the "With NYA now" group
    of its first shared view (the view the UI opens without a remembered one, with that
    view's saved columns; `ViewService.entry_groups`) and the "With NYA now" group last
    requested in the project (`_landing`: the view people reopen, kept past `max_age`). Both
    first, then the recents; at most `max_keys` groups a pass. `register(service)` (the
    registry, per project runtime) lets a project with no recents be kicked.

    The recents and the landing group are also kept in the project's config
    (`PREWARM_RECENT_KEY`, not a view input), so the first pass after a restart rebuilds what
    people used before it (each record's age counts from its stored time; older than
    `max_age` is dropped, the landing group is kept). Restored once per project and process,
    before the first pass or write; written on a background thread when a group is first
    remembered and at the end of every pass (minutes only: an unchanged list writes nothing).
    Read and written through the pre-warm store; failures are logged, never raised.

    Per document kind: an RFI service is registered / remembered as before (`_services`,
    `_landing` keyed by project); another kind's under (project, kind) (`_kind_services`,
    `_kind_landing`), so a second kind never replaces the first. A pass builds the RFI entry
    and landing groups first, then each other kind's, then the recents: another kind's groups
    never push the RFI entry point out of a pass. Stored records carry `"kind"` (none =
    "rfi") and are restored to that kind's service."""

    def __init__(self, *, max_keys: int = PREWARM_MAX_KEYS,
                 max_age: float = PREWARM_MAX_AGE_SECONDS,
                 debounce: float = PREWARM_DEBOUNCE_SECONDS,
                 write_debounce: float = PREWARM_WRITE_DEBOUNCE_SECONDS,
                 yield_seconds: float = PREWARM_YIELD_SECONDS,
                 monotonic: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, persist: bool = True):
        self.max_keys = max_keys
        self.max_age = max_age
        self.debounce = debounce
        self.write_debounce = write_debounce
        self.yield_seconds = yield_seconds
        self.monotonic = monotonic
        self.wall = wall
        self.persist = persist  # keep the recents in the project's config (across restarts)
        self._mu = threading.Lock()
        self._recent: OrderedDict[tuple, _Recent] = OrderedDict()
        # project -> its ViewService (entry-point groups) / last requested default group
        self._services: dict[str, Any] = {}
        self._landing: dict[str, tuple[tuple, _Recent]] = {}
        # the same per (project, kind) for the other document kinds
        self._kind_services: dict[tuple[str, str], Any] = {}
        self._kind_landing: dict[tuple[str, str], tuple[tuple, _Recent]] = {}
        self._threads: dict[str, threading.Thread] = {}
        # project -> time its pending (not yet served) pass may start (latest of the kicks)
        self._kicked: dict[str, float] = {}
        self.passes = 0  # passes started (tests / diagnostics)
        self.threads_started = 0
        # projects whose stored recents were read in this process (once each)
        self._restored: set[str] = set()
        self._restore_mu = threading.Lock()
        # project -> a persist thread runs; True = write again when it is done
        self._persisting: dict[str, bool] = {}
        self.persist_writes = 0  # tests / diagnostics
        # project -> its last pass and failure record (`stats`; exception class only)
        self._pass_stats: dict[str, dict] = {}

    def _pass_record(self, pid: str) -> dict:
        """Caller holds `_mu`."""
        rec = self._pass_stats.get(pid)
        if rec is None:
            rec = self._pass_stats[pid] = {
                "at": None, "built": 0, "total": 0, "ms": None, "restarted": 0,
                "failures": 0, "lastFailureAt": None, "lastFailure": None}
        return rec

    def stats(self) -> dict:
        """Diagnostics (admin portal): groups remembered, per project whether it has a
        landing group, and its last pass (wall time `at`, groups built of `total`, `ms`),
        passes restarted by a newer write, group failures (exception class name only)."""
        with self._mu:
            landing = {pid: pid in self._landing
                       for pid in {*self._services, *self._landing, *self._pass_stats}}
            return {"enabled": True, "remembered": len(self._recent), "landing": landing,
                    "passes": {pid: dict(rec) for pid, rec in self._pass_stats.items()}}

    def register(self, service) -> None:
        """The project's current ViewService: its entry point is pre-warmed on a kick even
        when nothing was requested yet (after a restart, a quiet night)."""
        kind = getattr(service, "kind", RFI)
        with self._mu:
            if kind == RFI:
                self._services[service.project_id] = service
            else:
                self._kind_services[(service.project_id, kind)] = service

    def retire_kinds(self, project_id: str, enabled) -> None:
        """The project's runtime was (re)built with `enabled` kinds: forget the services,
        landing groups and recents of every other kind (switched off: no group of it is built
        again; RFIs too). The project's stored recents are rewritten without them at the next
        pass. Never raises."""
        enabled = set(enabled)
        try:
            with self._mu:
                if RFI not in enabled:
                    self._services.pop(project_id, None)
                    self._landing.pop(project_id, None)
                for k in [k for k in self._kind_services
                          if k[0] == project_id and k[1] not in enabled]:
                    del self._kind_services[k]
                for k in [k for k in self._kind_landing
                          if k[0] == project_id and k[1] not in enabled]:
                    del self._kind_landing[k]
                for k in [k for k, r in self._recent.items()
                          if k[0] == project_id
                          and getattr(r.service, "kind", RFI) not in enabled]:
                    del self._recent[k]
        except Exception:  # noqa: BLE001 - a pre-warm never fails the runtime build
            log.exception("project %s: view pre-warm kinds not retired", project_id)

    def drop(self, project_id: str) -> None:
        """A deleted project: forget its services, recents, landing groups, pending kick and
        stats (a pass already running ends with its current pass). Never raises."""
        with self._mu:
            self._services.pop(project_id, None)
            self._landing.pop(project_id, None)
            self._kicked.pop(project_id, None)
            self._pass_stats.pop(project_id, None)
            for k in [k for k in self._kind_services if k[0] == project_id]:
                del self._kind_services[k]
            for k in [k for k in self._kind_landing if k[0] == project_id]:
                del self._kind_landing[k]
            for k in [k for k in self._recent if k[0] == project_id]:
                del self._recent[k]
            self._persisting.pop(project_id, None)  # a running save ends after its write
        with self._restore_mu:
            self._restored.discard(project_id)

    def _set_landing(self, pid: str, kind: str, value: tuple[tuple, _Recent]) -> None:
        """Caller holds `_mu`."""
        if kind == RFI:
            self._landing[pid] = value
        else:
            self._kind_landing[(pid, kind)] = value

    def note(self, service, view_id: str, user, fields, group: str, *,
             saved_query: bool) -> None:
        kind = getattr(service, "kind", RFI)
        key = _recent_key(service.project_id, view_id, group, fields, user, saved_query, kind)
        with self._mu:
            new = key not in self._recent
            recent = _Recent(service, view_id, user, fields, group, saved_query,
                             self.monotonic(), self.wall())
            self._recent[key] = recent
            self._recent.move_to_end(key)
            if group == DEFAULT_GROUP:
                self._set_landing(service.project_id, kind, (key, recent))
            while len(self._recent) > self.max_keys:
                self._recent.popitem(last=False)
        if new:
            self._persist_soon(service.project_id, service)

    def kick(self, project_id: str, *, write: bool = False) -> bool:
        """Pre-warm the project's entry point and recent groups in the background; False
        when it has neither (no registered service, nothing requested).
        `write`: kicked by a write route (debounced `write_debounce`, else `debounce`).
        Never blocks, never raises."""
        try:
            with self._mu:
                if (project_id not in self._services and project_id not in self._landing
                        and not any(k[0] == project_id for k in self._recent)
                        and not any(p == project_id for p, _ in self._kind_services)):
                    return False
                due = self.monotonic() + (self.write_debounce if write else self.debounce)
                self._kicked[project_id] = max(due, self._kicked.get(project_id, due))
                if project_id in self._threads:
                    return True  # the running thread starts (another) pass
                t = threading.Thread(target=self._run, args=(project_id,), daemon=True,
                                     name=f"view-prewarm-{project_id}")
                self._threads[project_id] = t
                self.threads_started += 1
            t.start()
            return True
        except Exception:  # noqa: BLE001 - a pre-warm never fails the caller
            log.exception("project %s: view pre-warm not started", project_id)
            with self._mu:
                self._threads.pop(project_id, None)
            return False

    def wait_idle(self, project_id: str, timeout: float = 10.0) -> bool:
        """Tests / diagnostics: wait for the project's pre-warm thread to end."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._mu:
                t = self._threads.get(project_id)
            if t is None:
                return True
            t.join(max(0.0, deadline - time.monotonic()))
        return False

    def _run(self, pid: str) -> None:
        try:
            while True:
                with self._mu:
                    kicked = self._kicked.get(pid)
                    if kicked is None:  # served: done (under the lock, so no kick is lost)
                        del self._threads[pid]
                        return
                wait = kicked - self.monotonic()
                if wait > 0:
                    time.sleep(wait)
                    continue
                with self._mu:
                    if self._kicked.get(pid) != kicked:
                        continue  # kicked again while debouncing
                    del self._kicked[pid]
                    self.passes += 1
                self._pass(pid)
        except BaseException:  # noqa: BLE001 - never kills anything but this thread
            log.exception("project %s: view pre-warm failed", pid)
            with self._mu:
                self._threads.pop(pid, None)
                self._kicked.pop(pid, None)

    # ------------------------------------------------------------ kept across restarts

    @staticmethod
    def _config_store(service):
        return service._prewarm_service().store

    def _restore(self, pid: str, service) -> None:
        """Once per project and process: add the stored recents (and landing group) that are
        not remembered in memory yet. Never raises."""
        if not self.persist or service is None:
            return
        with self._restore_mu:  # held to the end: a concurrent restore waits for the merge
            if pid in self._restored:
                return
            try:
                value = self._config_store(service).get_config(pid, PREWARM_RECENT_KEY)
            except Exception:  # noqa: BLE001 - retried before the next pass / write
                log.exception("project %s: view pre-warm recents not read", pid)
                return
            restored = self._merge_stored(pid, service, value)
            self._restored.add(pid)  # only now: a pass or write after it sees the merge
        if restored:
            log.info("project %s: view pre-warm restored %d recent groups", pid, restored)

    def _merge_stored(self, pid: str, service, value) -> int:
        """Add the stored records not remembered in memory; the number added. A record that
        is not one is skipped, never raised."""
        records = value.get("groups") if isinstance(value, dict) else None
        if not isinstance(records, list):
            return 0
        now_m, now_w = self.monotonic(), self.wall()
        # newest first: by stored time, then by stored position (the list is oldest first)
        parsed = [(p, _record_kind(records[i])) for i, p in sorted(
            ((i, p) for i, p in enumerate(map(_parse_record, records)) if p is not None),
            key=lambda ip: (ip[1][5], ip[0]), reverse=True)]
        restored = 0
        with self._mu:
            for (view, group, fields, user, sq, at, landing), kind in parsed:
                svc = self._service_for(pid, kind, service)
                if svc is None:  # the kind is not served here (switched off): dropped
                    continue
                age = max(0.0, now_w - at)
                key = _recent_key(pid, view, group, fields, user, sq, kind)
                r = _Recent(svc, view, user, fields, group, sq, now_m - age, at)
                held = (self._landing if kind == RFI else self._kind_landing)
                if landing and (pid if kind == RFI else (pid, kind)) not in held:
                    self._set_landing(pid, kind, (key, r))
                if age <= self.max_age and key not in self._recent:
                    # older than anything remembered in this process: behind it
                    self._recent[key] = r
                    self._recent.move_to_end(key, last=False)
                    restored += 1
            while len(self._recent) > self.max_keys:
                self._recent.popitem(last=False)
        return restored

    def _service_for(self, pid: str, kind: str, service):
        """The service a restored record of `kind` rebuilds through (caller holds `_mu`):
        `service` when it is of that kind, else the registered one; None = not served."""
        if getattr(service, "kind", RFI) == kind:
            return service
        if kind == RFI:
            return self._services.get(pid)
        return self._kind_services.get((pid, kind))

    def _landings(self, pid: str) -> list[tuple[tuple, _Recent]]:
        """The project's landing groups, RFI first, then the other kinds' (in `ALL_KINDS`
        order). Caller holds `_mu`."""
        out = [self._landing[pid]] if pid in self._landing else []
        out += [self._kind_landing[(pid, k)] for k in item_kinds.ALL_KINDS
                if k != RFI and (pid, k) in self._kind_landing]
        return out

    def _snapshot(self, pid: str) -> dict:
        """The project's recents (oldest first) and landing groups, as stored."""
        with self._mu:
            items = [r for k, r in self._recent.items() if k[0] == pid]
            landings = self._landings(pid)
        out = [_recent_record(r, False) for r in items]
        for landing in reversed(landings):  # the RFI landing record first, as before
            rec = _recent_record(landing[1], False)
            for o in out:
                if o == rec:
                    o["landing"] = True
                    break
            else:
                out.insert(0, {**rec, "landing": True})
        return {"v": PREWARM_PERSIST_VERSION, "groups": out}

    def _persist_now(self, pid: str, service) -> None:
        """Write the project's recents (after restoring the stored ones). Never raises."""
        if not self.persist or service is None:
            return
        try:
            if self._is_deleted(pid, service):
                return  # deleted: never write its recents again
            self._restore(pid, service)
            if pid not in self._restored:
                return  # never overwrite stored recents that could not be read
            self._config_store(service).set_config(pid, PREWARM_RECENT_KEY,
                                                   self._snapshot(pid))
            self.persist_writes += 1
        except Exception:  # noqa: BLE001 - a pre-warm never fails anything else
            log.exception("project %s: view pre-warm recents not saved", pid)

    def _persist_soon(self, pid: str, service) -> None:
        """`_persist_now` on a background thread (one per project; a burst -> one more
        write)."""
        if not self.persist:
            return
        with self._mu:
            if pid in self._persisting:
                self._persisting[pid] = True
                return
            self._persisting[pid] = False

        def run() -> None:
            while True:
                self._persist_now(pid, service)
                with self._mu:
                    if not self._persisting.get(pid):
                        self._persisting.pop(pid, None)
                        return
                    self._persisting[pid] = False
        try:
            threading.Thread(target=run, daemon=True, name=f"view-prewarm-save-{pid}").start()
        except Exception:  # noqa: BLE001
            log.exception("project %s: view pre-warm recents not saved", pid)
            with self._mu:
                self._persisting.pop(pid, None)

    def wait_saved(self, project_id: str, timeout: float = 10.0) -> bool:
        """Tests / diagnostics: wait for the project's background recents write to end."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._mu:
                if project_id not in self._persisting:
                    return True
            time.sleep(0.01)
        return False

    def _entry(self, pid: str, service) -> list[tuple[tuple, _Recent, bool]]:
        """The project's entry-point groups (`ViewService.entry_groups`); [] on a failure."""
        if service is None:
            return []
        try:
            groups = service.entry_groups()
        except Exception:  # noqa: BLE001 - the recents are still pre-warmed
            log.exception("project %s: view pre-warm entry point not read", pid)
            return []
        user = _PrewarmUser()
        kind = getattr(service, "kind", RFI)
        return [(_recent_key(pid, view_id, group, fields, user, True, kind),
                 _Recent(service, view_id, user, fields, group, True, self.monotonic()),
                 True)
                for view_id, fields, group in groups]

    def _todo(self, pid: str) -> list[tuple[tuple, _Recent, bool]]:
        """(key, group, entry point) to rebuild, in order: the first shared view's default
        group, the last requested default group (RFI first, then each other kind's), then the
        recents, most recent first; each key once, at most `max_keys`."""
        with self._mu:
            service = self._services.get(pid) or next(
                (s for (p, _), s in self._kind_services.items() if p == pid), None) or next(
                (r.service for k, r in reversed(self._recent.items()) if k[0] == pid), None)
        self._restore(pid, service)
        now = self.monotonic()
        with self._mu:
            for k in [k for k, r in self._recent.items()
                      if k[0] == pid and now - r.at > self.max_age]:
                del self._recent[k]
            service = self._services.get(pid)
            landing = self._landing.get(pid)
            others = [(self._kind_services.get((pid, k)), self._kind_landing.get((pid, k)))
                      for k in item_kinds.ALL_KINDS if k != RFI]
            recent = [(k, r, False) for k, r in reversed(self._recent.items()) if k[0] == pid]
        todo = self._entry(pid, service)
        if landing is not None:
            todo.append((landing[0], landing[1], True))
        for kind_service, kind_landing in others:
            todo += self._entry(pid, kind_service)
            if kind_landing is not None:
                todo.append((kind_landing[0], kind_landing[1], True))
        seen: set[tuple] = set()
        out = []
        for item in todo + recent:
            if item[0] not in seen:
                seen.add(item[0])
                out.append(item)
        return out[:self.max_keys]

    def _pass(self, pid: str) -> None:
        if self._deleted(pid):
            return
        todo = self._todo(pid)
        t0 = time.perf_counter()
        built = 0
        for k, r, entry in todo:
            with self._mu:
                if pid in self._kicked:
                    log.info("project %s: view pre-warm restarted by a newer write", pid)
                    self._pass_record(pid)["restarted"] += 1
                    return  # the next pass (newer generation) supersedes this one
            try:
                with PREWARM_BUILD_SLOT:  # one pre-warm build at a time, every project
                    if not FOREGROUND_BUILDS.wait_idle(self.yield_seconds):
                        log.info("project %s: view pre-warm waited %.0f s for requests",
                                 pid, self.yield_seconds)
                    with self._mu:
                        if pid in self._kicked:
                            log.info("project %s: view pre-warm restarted by a newer write",
                                     pid)
                            self._pass_record(pid)["restarted"] += 1
                            return
                    built += bool(r.service.prewarm_group(
                        r.view_id, r.user, r.fields, r.group, saved_query=r.saved_query,
                        health=entry))
            except NotFound:
                with self._mu:
                    if self._recent.get(k) is r:
                        del self._recent[k]  # the view is gone (or no longer theirs)
                    if self._landing.get(pid, (None, None))[1] is r:
                        del self._landing[pid]
                    for lk in [lk for lk, v in self._kind_landing.items()
                               if lk[0] == pid and v[1] is r]:
                        del self._kind_landing[lk]
            except Exception as e:  # noqa: BLE001 - one group never stops the others
                log.exception("project %s: pre-warm of view %s (%s) failed", pid, r.view_id,
                              r.group)
                with self._mu:
                    rec = self._pass_record(pid)
                    rec["failures"] += 1
                    rec["lastFailureAt"] = self.wall()
                    rec["lastFailure"] = type(e).__name__  # never the message
        with self._mu:
            rec = self._pass_record(pid)
            rec.update(at=self.wall(), built=built, total=len(todo),
                       ms=round((time.perf_counter() - t0) * 1000.0, 1))
        if todo:
            log.info("project %s: view pre-warm built %d of %d groups in %.0f ms", pid, built,
                     len(todo), (time.perf_counter() - t0) * 1000.0)
            self._persist_soon(pid, todo[0][1].service)  # the one writer per project
            memtrim.trim("pre-warm")  # never raises

    def _deleted(self, pid: str) -> bool:
        """The project was deleted (maybe by another instance): drop its state here, True.
        Unknown (no service, a failed read) counts as not deleted."""
        with self._mu:
            service = self._services.get(pid) or next(
                (v for (p, _), v in self._kind_services.items() if p == pid), None)
        if not self._is_deleted(pid, service):
            return False
        log.info("project %s: deleted, view pre-warm state dropped", pid)
        self.drop(pid)
        return True

    def _is_deleted(self, pid: str, service) -> bool:
        """The store reads the project as unknown (deleted). No service or a failed read:
        False (the build reads it again anyway)."""
        if service is None:
            return False
        try:
            return self._config_store(service).get_project(pid) is None
        except Exception:  # noqa: BLE001
            return False


def cache_stats(prewarm: GroupPrewarmer | None = None) -> dict:
    """The process-wide view caches' stats (admin portal): built groups, per-RFI memos,
    coverage counts, row snapshots and the pre-warm (`prewarm`: the registry's, None = off).
    View-build kinds are not here: `obs.metrics()["views"]` counts them."""
    return {"groups": GROUP_CACHE.stats(), "rowMemos": ROW_MEMOS.stats(),
            "health": HEALTH_CACHE.stats(), "rowSnapshots": ROW_SNAPSHOTS.stats(),
            "prewarm": prewarm.stats() if prewarm is not None else {"enabled": False}}


@dataclass
class _ViewPlan:
    """One saved view compiled for a request. A part that can't be used is None (skipped with
    a warning, never a 500 or a blank view)."""
    view: dict
    base: CompiledBase | None
    filter: Compiled | None


@dataclass
class DashboardInput:
    """One dashboard build's input (`ViewService.dashboard_members`): the "All" group rows,
    their versions (None while the scope / received rule is being re-derived: no memo), the
    view's decisions, plan and saved query (project scope: {}, None, []), the request and
    condition contexts, the warnings, the view (None: project scope), the generation it was
    read under and the project-wide rows per stored group (before any view placement)."""
    rows: list[StoredRfi]
    versions: dict[str, str] | None
    decisions: dict
    plan: _ViewPlan | None
    saved: list[str]
    ctx: dict
    cctx: ConditionContext
    warnings: list[str]
    view: dict | None
    gen: str
    group_counts: dict[int, int]


def _group_key(group) -> str:
    """A view group key (`GROUP_KEYS`; None = the default); else ValueError("invalid_group")."""
    if group is None:
        return DEFAULT_GROUP
    if group not in GROUP_KEYS:
        raise ValueError("invalid_group")
    return group


def _owner_key(user) -> str:
    """A private view's owner: the lower-cased email (`views.owner_key`)."""
    return str(getattr(user, "upn", "") or "").strip().lower()


class _SubmittalItem:
    """One `SubmittalRow` as the shared group / decision path reads it: `data` is its
    `submittal_rows.engine_data` (computed once, on first use: a row reused from the memo never
    builds it), plus the stored columns the path checks. Never mutated."""

    __slots__ = ("row", "names", "_data")

    def __init__(self, row: SubmittalRow, names: submittal_rows.SubmittalNames):
        self.row = row
        self.names = names
        self._data = None

    @property
    def data(self) -> dict:
        if self._data is None:
            self._data = submittal_rows.engine_data(self.row, self.names)
        return self._data

    @property
    def item(self):
        return self.row.item

    @property
    def id(self) -> str:
        """The table row's key (`submittal_revisions.row_key`); never the bare item id."""
        key = self.row.row_key
        if not key:
            raise ValueError("a submittal table row needs its row key")
        return key

    @property
    def has_detail(self) -> bool:
        return self.row.item.has_detail

    @property
    def revision(self):
        return self.row.revision_no


@dataclass(frozen=True)
class ItemAccess:
    """How the shared group build reads one listed item of a kind: its id, number, search
    text (lower case), the per-user `newState` inputs (created, NYA joined, first seen,
    source updated), its sort key within a bucket (descending) and "back with NYA since"."""
    id: Callable[[Any], Any]
    number: Callable[[Any], str]
    hay: Callable[[Any], str]
    when: Callable[[Any], tuple]
    order: Callable[[Any], Any]
    back_with_nya_since: Callable[[Any], Any]


def _sub_when(s: _SubmittalItem) -> tuple:
    # created = revision r's received-from-submitter (r > 0), else the record's createdAt;
    # joined / first seen = the revision row's; updated: the current row only (history rows
    # never flash "updated")
    row = s.row
    item = row.item
    created = None
    if row.revision_no:
        rev = next((x for x in row.revisions or () if isinstance(x, dict)
                    and x.get("number") == row.revision_no), None)
        created = parse_ts((rev or {}).get("receivedFromSubmitter"))
    if created is None:
        created = parse_ts((item.data or {}).get("createdAt"))
    return (created, row.rev_nya_first_seen_at,
            row.rev_first_seen_at or item.first_seen_at,
            item.source_updated_at if row.is_current else None)


def _sub_order(s: _SubmittalItem) -> tuple:
    # numbered first (newest number first, natural order), unnumbered last; then the
    # submittal id (keeps one submittal's rows together) and the revision (the bucket sort is
    # descending: rev 1 above rev 0)
    row = s.row
    item = row.item
    return (item.number is not None,
            str((item.data or {}).get("numberSort") or item.number or ""),
            item.id, row.revision_no if row.revision_no is not None else -1)


def _terms_match(hay: str, terms: list[str]) -> bool:
    """`matches_query`'s OR over an already lowered search text (`ItemAccess.hay`)."""
    return any(t.lower() in hay for t in terms)


def _sub_hay(s: _SubmittalItem) -> str:
    """The search box's text of a submittal row: the record's (`search_text`) plus the row's
    label ("03 30 00-12 rev 2"), so "00280 rev 1" finds that revision's row only (cached and
    uncached builds alike: `_select` matches terms against this text too)."""
    row = s.row
    hay = search_text(row.item.data or {}, item_kinds.SUBMITTAL)
    if row.row_key and row.revision_no is not None:
        hay += " \n" + submittal_revisions.submittal_revision_label(row.item.number,
                                                                     row.revision_no)
    return hay.lower()


def _rfi_row_id(r: StoredRfi):
    """An RFI table row's key: a round row's (`rfi_rounds.row_key`), else the RFI id."""
    v = r.round_view
    return v.key if v is not None else r.data.get("id")


def _rfi_hay(r: StoredRfi) -> str:
    """The search box's text of an RFI row (`search_text`), plus a later round's label
    ("4487.1 (reopened)") so the round row is found by its name."""
    hay = search_text(r.data)
    v = r.round_view
    if v is not None and v.round_no > 1:
        hay += " \n" + rfi_rounds.round_label(r.data.get("customIdentifier"), v.round_no)
    return hay.lower()


def _rfi_when(r: StoredRfi) -> tuple:
    """`newState` inputs of an RFI row: created (a later round: its start), joined (the
    current round: entering "With NYA now"; an earlier round: its own mark), first seen, ACC
    updated (the current round only)."""
    v = r.round_view
    created = (v.start if v is not None and v.round_no > 1
               else parse_ts(r.data.get("createdAt")))
    return (created, r.became_candidate_at, r.first_seen_at, r.acc_updated_at)


ITEM_ACCESS: dict[str, ItemAccess] = {
    RFI: ItemAccess(
        id=_rfi_row_id,
        number=lambda r: str(r.data.get("customIdentifier") or ""),
        hay=_rfi_hay,
        when=_rfi_when,
        order=lambda r: None,
        back_with_nya_since=lambda r: None),  # RFIs: `_row` computes it (nya_ball)
    item_kinds.SUBMITTAL: ItemAccess(
        id=lambda s: s.id,
        number=lambda s: str(s.row.item.number or ""),
        hay=_sub_hay,
        when=_sub_when,
        order=_sub_order,
        back_with_nya_since=lambda s: None),  # off for submittals in this release
}


_MENTION_TEXT_KEYS = ("question", "officialResponse", "suggestedAnswer")


class _ReadOnce:
    """One request's reads of `store`: each `get_*` call is read once (by name and
    arguments); the same object is returned on repeat. Read-only use only."""

    def __init__(self, store):
        self._store = store
        self._memo: dict[tuple, Any] = {}

    def __getattr__(self, name: str):
        if not name.startswith("get_"):
            return getattr(self._store, name)

        def read(*args):
            key = (name, *args)
            if key not in self._memo:
                self._memo[key] = getattr(self._store, name)(*args)
            return self._memo[key]
        return read


def _name_mentions(flat: dict, people: dict) -> None:
    """View rows' and the detail panel's free text (question, official response, suggested
    answer, response texts) with inline `@{...}` mentions read as `@<name>`
    (`history.replace_mentions`),
    never their ids. `flat` is a display copy; response dicts are copied, the stored RFI is
    not touched."""
    for key in _MENTION_TEXT_KEYS:
        if isinstance(flat.get(key), str):
            flat[key] = replace_mentions(flat[key], people)
    if isinstance(flat.get("responses"), list):
        flat["responses"] = [
            {**r, "text": replace_mentions(r["text"], people)}
            if isinstance(r, dict) and isinstance(r.get("text"), str) else r
            for r in flat["responses"]]


class ViewService:
    def __init__(self, store, project_id: str, now: Callable[[], datetime] | None = None, *,
                 prewarm: GroupPrewarmer | None = None, prewarm_store=None,
                 generation_ttl: float = 0.0, kind: str = RFI):
        self.store = store
        # the document kind this service serves (`item_kinds`; RFI: today's paths unchanged)
        self.spec = item_kinds.spec(kind)
        self.kind = kind
        # seconds a request may reuse the view generation read by an earlier one
        # (`GENERATIONS`; 0 = read per request). The app's services use
        # GENERATION_TTL_SECONDS and forget it after their own writes.
        self.generation_ttl = generation_ttl
        # records the groups this service serves and rebuilds them after writes (None: off)
        self.prewarm = prewarm
        # pre-warm builds read through this store (its own small pool, so they never take a
        # request connection); None = `store`. Results are cached under `store`'s key.
        self.prewarm_store = prewarm_store
        self._cache_store = store  # whose id keys GROUP_CACHE entries
        self._prewarm_view: ViewService | None = None
        # whose `_conditions_catalog` this service reads and fills: itself, or for the
        # pre-warm sibling the request service (so a pre-warm also warms GET /views)
        self._catalog_owner: ViewService = self
        self.project_id = project_id
        self.now = now or getattr(store, "now", None) or (lambda: datetime.now(timezone.utc))
        # (data version, project catalog, catalog with value lists): the conditions catalog
        # needs every stored RFI, so it is rebuilt only when a sync ran or the catalog changed
        self._conditions_catalog: tuple | None = None
        # request contexts per kind: (key with the view generation, context) - `_cached_ctx`
        self._ctx_cache: dict[Any, tuple] = {}
        # another kind: the context reads of `_kind_conditions_ctx` (key: the generation's
        # context part and the Pacific date, value) - reused when only the rows part moved
        self._kind_ctx_reads: tuple | None = None
        # `listed_in_view`: (view id, version, context key) -> (plan, scope test)
        self._listed_plans: OrderedDict = OrderedDict()

    # ------------------------------------------------------------------ helpers

    def _catalog(self, store=None) -> Catalog:
        """The project's field catalog; built once per request (`_context` / `rfi_detail`),
        never per RFI. `store`: read through it instead (`rfi_detail`'s read-once store)."""
        store = store if store is not None else self.store
        if self.kind != RFI:  # another kind's own catalog, never the RFI one
            return load_catalog(store, self.project_id, self.kind)
        return load_catalog(store, self.project_id)

    @staticmethod
    def _detail_order(catalog: Catalog) -> list[str]:
        """Visible custom field keys in detail-panel order: the catalog's order."""
        return [f.key for f in catalog.fields if f.origin == "custom" and f.visible]

    def _highlights(self, catalog: Catalog, cctx: ConditionContext | None = None, *,
                    project: dict | None = None) -> highlights.HighlightEval:
        """The request's highlights (the project's rules). Rules compile with `cctx` when the
        request already built one; otherwise with a context built only when there is an
        enabled rule: the bare catalog (no read of every RFI) unless a rule uses a value-list
        field, then the cached conditions context. `project`: the row the request read."""
        def factory(conds: list) -> ConditionContext:
            got = cctx if cctx is not None else self.rules_context(conds, catalog)
            return dc_replace(got, highlight=True)  # may read `HIGHLIGHT_KEYS` (`_row`)

        return highlights.for_view(self.store, self.project_id, factory, project=project,
                                   kind=self.kind)

    def rules_context(self, conds: list, catalog: Catalog | None = None) -> ConditionContext:
        """The condition context to compile, validate or describe `conds` (highlight rule
        conditions): the bare catalog (no read of every RFI) unless one of them uses a
        value-list field (Discipline / Category), then the cached conditions context."""
        catalog = catalog if catalog is not None else self._catalog()
        if self.kind != RFI or cproject.needs_value_lists(conds):
            return self._conditions_context(catalog)
        return cproject.context(self.store, self.project_id, catalog=catalog,
                                now=self.now().astimezone(PT))

    def _base_context(self) -> dict:
        identity = self.store.get_acc_identity(self.project_id)
        types = self.store.get_config(self.project_id, "rfi_types") or {}
        catalog = self._catalog()
        # cell text: every option's label ("Unnamed option N" when unnamed, never an id)
        option_map = catalog.option_display_labels()
        return {
            "identity": identity,
            "user_id": identity.get("user_id") if identity else None,
            # D5: whose responses are NYA's answer ("Responded by NYA"); the account alone
            # unless "What counts as NYA" turns `answersByPeople` on
            "answerers": nya_parties.store_answerers(
                self.store, self.project_id, identity.get("user_id") if identity else None),
            "types": types,
            "locations": self.store.get_locations(self.project_id),
            "option_map": option_map,
            "date_keys": catalog.date_keys(),
            "catalog": catalog,
            # when the project last switched into conditions mode: an earlier group-1 stamp
            # is no observed entry ("Back with NYA", `nya_ball.observed_entry`)
            "conditions_since": self.store.conditions_since(self.project_id),
            # the RFI review time ("NYA due (calculated)", the INC 3 log's due column); its config
            # key is an RFI context input, so this context is rebuilt when it changes
            "review_time": review_time.read(self.store, self.project_id, RFI),
            # which due date counts for "overdue" (dashboard, "Engr" tally); an RFI context
            # input as well (`review_time.OVERDUE_BY_KEY`)
            "overdue_by": review_time.read_overdue_by(self.store, self.project_id),
        }

    @staticmethod
    def _wants(fields, key: str, star: bool = True) -> bool:
        if fields == "*":
            return star
        return fields is not None and key in fields

    @staticmethod
    def _highlight_reads(ctx: dict | None) -> frozenset[str]:
        hl = (ctx or {}).get("highlights")
        return hl.reads if hl is not None else frozenset()

    def _derived(self, rfis: list[StoredRfi], fields,
                 ctx: dict | None = None) -> dict[str, dict] | None:
        """Per-RFI derived data (one query), only when a derived field is requested or a
        highlight rule reads "NYA due (calculated)". Another kind: None (its rows carry their
        derived values: `SubmittalRow`)."""
        if self.kind != RFI:
            return None
        if not (self._wants(fields, RECEIVED_FIELD) or self._wants(fields, RESPONDED_FIELD)
                or self._wants(fields, INC3_LOG_FIELD, star=False)
                or self._wants(fields, NYA_REVIEW_FIELD, star=False)
                or NYA_REVIEW_FIELD in self._highlight_reads(ctx)):
            return None
        ids = [r.data.get("id") for r in rfis if r.data.get("id")]
        return self.store.get_rfi_derived(self.project_id, ids) if ids else {}

    def _new_state(self, rfi: StoredRfi, last: datetime | None) -> str | None:
        """User rule 2026-11-25: flag ACC activity from the last 24 h. "new" = created in ACC, or
        assigned to NYA after our first import, within the window; "updated" = changed in ACC
        within the window. The user's "mark all seen" cutoff narrows the window. Another kind:
        its `ItemAccess.when` (a submittal: created, NYA first saw it, first seen, source
        updated)."""
        return self._new_state_at(*ITEM_ACCESS[self.kind].when(rfi), last)

    def _new_state_at(self, created: datetime | None, joined: datetime | None,
                      first_seen: datetime, updated: datetime | None,
                      last: datetime | None) -> str | None:
        """`_new_state` from the RFI's created / became-candidate / first-seen / ACC-updated
        times."""
        return self._new_state_since(created, joined, first_seen, updated,
                                     self._new_state_cutoff(last))

    def _new_state_cutoff(self, last: datetime | None) -> datetime:
        """What is newer than this is new / updated: the last visit, at most `NEW_WINDOW` ago
        (one clock read per request, not per row)."""
        cutoff = self.now() - NEW_WINDOW
        return last if last is not None and last > cutoff else cutoff

    @staticmethod
    def _new_state_since(created: datetime | None, joined: datetime | None,
                         first_seen: datetime, updated: datetime | None,
                         cutoff: datetime) -> str | None:
        if created is not None and created > cutoff:
            return "new"
        if joined is not None and joined > cutoff and joined > first_seen:
            return "new"
        if updated is not None and updated > cutoff:
            return "updated"
        return None

    @staticmethod
    def _decision_first(meta: dict, d: ViewDecision | None, fresh: bool,
                        matched: bool) -> str | None:
        """Apply a stored decision to `meta`: the bucket it decides (a fresh decision on a
        matching RFI -> items / rejected; else stale -> review), None when there is none."""
        if d is not None:
            meta["decisionVersion"] = d.version  # tombstones too: the next expectedVersion
        if d is None or d.decision is None:
            return None
        meta["decision"] = d.decision
        if fresh and matched:
            return "items" if d.decision == "accepted" else "rejected"
        meta["decisionStale"] = True
        suffix = "signals removed" if not matched else "signals changed"
        meta["reason"] = f"{meta['reason']}; {suffix}" if meta["reason"] else suffix
        return "review"

    def _item_row(self, item: _SubmittalItem, meta: dict, new_state: str | None, fields,
                  ctx: dict) -> dict:
        """Another kind's table row (`submittal_rows.build_row`, flags from the request's
        highlights on the engine data) with the view's meta and `newState`, picked to
        `fields`. "Back with NYA since" is off for submittals (always None)."""
        row = submittal_rows.build_row(item.row, ctx, "*", data=item.data)
        row.update(meta)
        row["newState"] = new_state
        if self._wants(fields, BACK_FIELD):
            row[BACK_FIELD] = None
        return submittal_rows.pick_fields(row, fields)

    def _row(self, rfi: StoredRfi, meta: dict, new_state: str | None, fields, ctx: dict,
             derived: dict[str, dict] | None = None) -> dict:
        if self.kind != RFI:
            return self._item_row(rfi, meta, new_state, fields, ctx)
        row = flatten_custom_attributes(rfi.data, ctx["locations"], options=ctx["option_map"],
                                        dates=ctx["date_keys"])
        # Resolve before deriving export fields, using at most one people read per request.
        # Ordinary rows need neither that read nor mention parsing/copies of their responses.
        responses = row.get("responses")
        if (any(isinstance(row.get(k), str) and "@{" in row[k] for k in _MENTION_TEXT_KEYS)
                or (isinstance(responses, list) and any(
                    isinstance(r, dict) and isinstance(r.get("text"), str) and "@{" in r["text"]
                    for r in responses))):
            if "people" not in ctx:
                ctx["people"] = self.store.get_people(self.project_id)
            _name_mentions(row, ctx["people"])
        row.update(meta)
        row["newState"] = new_state
        hl_due = NYA_REVIEW_FIELD in ctx["highlights"].reads
        if not hl_due:
            row["flags"] = ctx["highlights"].row(rfi.data)
        back = nya_ball.back_with_nya_since(
            rfi.data, view_group=rfi.view_group, became=rfi.became_candidate_at,
            first_seen=rfi.first_seen_at, conditions_since=ctx.get("conditions_since"),
            user_id=ctx["user_id"])
        back_iso = back.isoformat() if back is not None else None
        if self._wants(fields, BACK_FIELD):
            row[BACK_FIELD] = back_iso
        due_iso = None
        rv = rfi.round_view  # a round row of a reopened RFI (`expand_rounds`), else None
        unknown = rfi_rounds.row_answer_unknown(rfi)  # its NYA answer can't count yet
        if derived is not None:
            extra = derived.get(rfi.data.get("id")) or {}
            received = self._round_received(rfi, extra, ctx.get("received"))
            if self._wants(fields, RECEIVED_FIELD):
                row[RECEIVED_FIELD] = received.isoformat() if received else None
            if self._wants(fields, RESPONDED_FIELD):
                # blank without a receipt date ("at/after Received by NYA"); a round: before
                # its end
                if unknown:  # a current round the log has not confirmed yet: not answered
                    responded = None  # (it stays with NYA until confirmed)
                elif rv is None:
                    responded = (inc3_log.first_response_at(rfi.data, received, ctx["answerers"])
                                 if received is not None else None)
                else:
                    responded = rfi_rounds.round_responded(rv.rfi_data, received, rv.end,
                                                           ctx["answerers"])
                row[RESPONDED_FIELD] = responded.isoformat() if responded else None
            rt = ctx.get("review_time")
            due_iso = self.review_due_iso(received, rt)
            if self._wants(fields, NYA_REVIEW_FIELD, star=False):
                row[NYA_REVIEW_FIELD] = due_iso
            if self._wants(fields, INC3_LOG_FIELD, star=False):
                row[INC3_LOG_FIELD] = inc3_log.log_row(
                    row, user_id=ctx["user_id"], received=received,
                    attachment_names=[f["name"] for f in display_files(extra) or []],
                    fields=self._log_fields(ctx), review_time=rt,
                    round_no=rv.round_no if rv is not None else None,
                    round_start=rv.start if rv is not None else None,
                    round_end=rv.end if rv is not None else None,
                    answer_unknown=unknown)
        if hl_due:  # a rule reads "NYA due (calculated)": the value the column shows
            row["flags"] = ctx["highlights"].row(self.highlight_data(
                rfi, received if derived is not None else None, due_iso, ctx))
        if fields == "*":
            out = dict(row)
            for k in ROW_META:
                out.setdefault(k, None)
        else:
            out = pick_fields(row, fields)
        if back_iso is not None:
            out["_backWithNya"] = back_iso  # a marker, not a column: kept whatever `fields`
        if rv is not None:  # a round row: its key, RFI id and round (kept whatever `fields`)
            out["id"] = rv.key
            out["rfiId"] = rfi.data.get("id")
            out["round"] = rv.round_no
            out["roundCount"] = rv.count
            out["isCurrentRound"] = rv.is_current
            if not rv.is_current:
                out["_blank"] = rfi_rounds.blank_reasons(rv.rfi_data)
        return out

    def _round_received(self, rfi: StoredRfi, extra: dict, spec) -> datetime | None:
        """"Received by NYA" of a table row: the RFI's own (`_received`; round 1 too), a later
        round's own (`RoundView.received`)."""
        rv = rfi.round_view
        if rv is not None and rv.round_no > 1:
            return rv.received
        data = rv.rfi_data if rv is not None else rfi.data
        return self._received(data, extra, spec)

    @staticmethod
    def review_due_iso(received: datetime | None, rt) -> str | None:
        """"NYA due (calculated)": the Pacific date of "Received by NYA" + the RFI review
        time (`rt`, None = the default), ISO; None without a received date."""
        due = review_time.due_date(inc3_log.pt_date(received), rt or review_time.DEFAULTS[RFI])
        return due.isoformat() if due else None

    def _earlier_accounts(self, ctx: dict, user_id: str | None) -> frozenset[str]:
        """The project's other NYA accounts (their answers are NYA's), read once per request
        context (`_earlier` is dropped with the context)."""
        got = ctx.get("_earlier")
        if got is None:
            got = ctx["_earlier"] = frozenset(
                a for a in self.store.nya_seen_accounts(self.project_id) if a and a != user_id)
        return got

    def highlight_data(self, rfi: StoredRfi, received: datetime | None, due_iso: str | None,
                       ctx: dict) -> dict:
        """The data an RFI's highlight rules read when one reads "NYA due (calculated)": the
        stored data + `nyaReviewDue` (as the column) + `engine.NYA_AWAITING_KEY` (in "With
        NYA now" and awaiting NYA, `nya_ball.ball_state`: the dashboard's and the tally's
        gate, so "is overdue" agrees with their overdue counts)."""
        from backend.conditions.engine import NYA_AWAITING_KEY

        user_id = ctx.get("user_id")
        awaiting = rfi.view_group == 1 and nya_ball.ball_state(
            rfi.data, received_at=received, became_candidate_at=rfi.became_candidate_at,
            first_seen_at=rfi.first_seen_at, conditions_since=ctx.get("conditions_since"),
            user_id=user_id,
            earlier_accounts=self._earlier_accounts(ctx, user_id)) == "awaiting"
        if rfi.view_group == 1 and rfi_rounds.row_answer_unknown(rfi):
            awaiting = True  # a current round the log has not confirmed: not answered yet
        return {**rfi.data, NYA_REVIEW_FIELD: due_iso, NYA_AWAITING_KEY: awaiting}

    def with_highlight_values(self, datas: list[dict], cctx: ConditionContext) -> list[dict]:
        """RFI data (Try it of a highlight rule) as the table highlights it (`highlight_data`;
        one derived and one stored-row read)."""
        ids = [d.get("id") for d in datas if d.get("id")]
        derived = self.store.get_rfi_derived(self.project_id, ids) if ids else {}
        stored = self.store.get_rfis(self.project_id, ids) if ids else {}
        spec = self._received_spec(cctx)
        rt = review_time.read(self.store, self.project_id, RFI)
        ctx = {"user_id": cctx.connection_user_id,
               "conditions_since": self.store.conditions_since(self.project_id)}
        out = []
        for d in datas:
            received = self._received(d, derived.get(d.get("id")) or {}, spec)
            due = self.review_due_iso(received, rt)
            rfi = stored.get(d.get("id"))
            out.append(self.highlight_data(rfi, received, due, ctx) if rfi is not None
                       else {**d, NYA_REVIEW_FIELD: due})
        return out

    def _log_fields(self, ctx: dict) -> inc3_log.LogFields:
        """The INC 3 log's custom fields (by name), found once per context; a missing or
        ambiguous one is logged (the export names it too)."""
        found = ctx.get("inc3_fields")
        if found is None:
            found = ctx["inc3_fields"] = inc3_log.log_fields(ctx["catalog"])
            for column, why in found.blank().items():
                log.warning("project %s: INC 3 log column %s left blank: %s",
                            self.project_id, column, why)
        return found

    @staticmethod
    def received_source(data: dict, extra: dict, spec: tuple[dict, str] | None
                        ) -> tuple[datetime | None, str | None]:
        """"Received by NYA" and where it came from. With `spec` (the definition and its
        hash) and a value derived with the current definition: the v2 history time (reason
        None), else the definition's own fallback field ("rule_not_in_history"); when that
        gives nothing, the legacy value: the stored v1 time ("legacy_rule") or opened /
        created ("rule_not_in_history"). A stale or missing hash: the legacy value
        ("history_unread") -- the old value shows until re-derived, never a blank. Nothing
        readable -> (None, None)."""
        if spec is not None and extra.get("receivedDefHash") == spec[1]:
            v2 = extra.get("receivedAtV2")
            if v2 is not None:
                return v2, None
            got = received_value(data, None, spec[0])
            if got is not None:
                return got, "rule_not_in_history"
            v1 = extra.get("receivedAt")
            if v1 is not None:
                return v1, "legacy_rule"
            got = received_fallback(data, None)
            return (got, "rule_not_in_history") if got is not None else (None, None)
        got = received_fallback(data, extra.get("receivedAt"))
        return (got, "history_unread") if got is not None else (None, None)

    @staticmethod
    def _received(data: dict, extra: dict, spec: tuple[dict, str] | None) -> datetime | None:
        """"Received by NYA" (`received_source` without the reason)."""
        return ViewService.received_source(data, extra, spec)[0]

    shown_received = _received  # public: the "Received by NYA" a view shows (Try it)

    @staticmethod
    def _parse_fields(fields):
        if fields is None or fields == "*":
            return fields
        if isinstance(fields, str):
            return [f.strip() for f in fields.split(",") if f.strip()]
        return list(fields)

    # ------------------------------------------------------------------ views

    def get_view(self, view, user, q: str = "", fields=None, group: str | None = DEFAULT_GROUP,
                 notices: bool = False) -> dict:
        """The by-name view route: the shared view whose id or name is `view` (an INC-named
        view drops `q`'s terms for its own increment, as before) with the group `group` (as
        `get_view_rows`). Unknown group -> ValueError("invalid_group")."""
        t0 = time.perf_counter()
        group = _group_key(group)
        gen = self._generation()  # first: see get_view_rows
        project = self.store.get_project(self.project_id) or {}  # read once per request
        cproject.effective_mode(project)  # logs a row still on a retired mode
        saved = self._alias(view)
        terms = parse_query(q)
        n = parse_view_increment(saved["name"])
        if n is not None:
            terms = strip_increment_terms(terms, n)
        return self._view_rows(saved, user, terms, fields, t0=t0, project=project,
                               group=group, notices=notices, gen=gen)

    @staticmethod
    def _base_warnings(ctx: dict) -> list[str]:
        warnings: list[str] = []
        identity = ctx["identity"]
        if not identity or not identity.get("connected"):
            warnings.append(WARN_DISCONNECTED)
        if "types" in ctx and not ctx["types"]:  # RFI contexts only (RFI types)
            warnings.append(WARN_NO_TYPES)
        return warnings

    def _sync_warnings(self, warnings: list[str], user, ctx: dict, pending: int) -> dict:
        """Append the sync / pending / flag warnings; returns `sync_health` (RFI: today's
        call; another kind: that kind's sync state and runs, so its view never shows an RFI
        run's error or staleness). Another kind's unread details are a coverage notice
        (`_kind_group_payload`), not a warning."""
        if self.kind == RFI:
            sync = self.store.sync_health(self.project_id)
        else:
            sync = self.store.sync_health(self.project_id, item_kind=self.kind)
        stale = self.stale_warning(sync)
        if stale is not None:
            warnings.append(stale)
        if pending and self.kind == RFI:
            warnings.append(f"details pending for {pending} RFIs")
        if ctx["highlights"].unreadable:
            # anyone could mistake "no highlights" for "nothing matched": say it to everyone
            warnings.append(highlights.WARN_RULES_UNREADABLE)
        return sync

    def stale_warning(self, sync: dict) -> str | None:
        """`WARN_STALE` when the changes-only sync never succeeded or is older than
        `STALE_INCREMENTAL_SECONDS` (`sync`: `Store.sync_health`), else None. Users are warned
        only when the changes-only sync is behind (that is what they see); an overdue full
        sync stays visible to monitoring via sync.stale."""
        inc_ok = parse_ts(sync.get("lastIncrementalSuccessAt"))
        if inc_ok is None or self.now() - inc_ok > timedelta(seconds=STALE_INCREMENTAL_SECONDS):
            return WARN_STALE
        return None

    # ------------------------------------------------------------------ saved views

    def _conditions_context(self, catalog: Catalog | None = None) -> ConditionContext:
        """The project's condition context. Its catalog (Discipline / Category as lists of the
        stored values) reads every stored RFI, so it is cached per data version: rebuilt only
        when RFI rows were actually written (`get_rfi_data_version`; a refresh sync that changed
        nothing keeps it warm) or the project catalog changed."""
        catalog = catalog if catalog is not None else self._catalog()
        if self.kind != RFI:
            # another kind: its catalog and tag sets (no value lists, no RFI rows read)
            return cproject.context(self.store, self.project_id, catalog=catalog,
                                    now=self.now().astimezone(PT), kind=self.kind)
        version = self.store.get_rfi_data_version(self.project_id)
        owner = self._catalog_owner
        hit = owner._conditions_catalog
        if hit is not None and hit[0] == version and hit[1] == catalog:
            lists = hit[2]
        else:
            lists = with_value_lists(catalog, self._live_at(version))
            owner._conditions_catalog = (version, catalog, lists)
        return cproject.context(self.store, self.project_id, catalog=lists,
                                now=self.now().astimezone(PT))

    def _live_at(self, version: str) -> list[dict]:
        # kept under the cache store (read through this service's store): the pre-warm
        # sibling fills the request service's entry, never a second copy of the rows
        if self.kind != RFI:  # the RFI data version says nothing about another kind's rows
            raise ValueError("live rows by data version are RFI-only")
        return LIVE_ROWS.get(self._cache_store, self.project_id, version,
                             lambda: self._snapshot(("data", version)).live_data())

    def _snapshot(self, token) -> _Snapshot:
        """The project's live rows of this service's kind, current for `token`
        (`ROW_SNAPSHOTS`), read through this service's store, kept under its cache store."""
        return ROW_SNAPSHOTS.get(self.store, self._cache_store, self.project_id, token,
                                 kind=self.kind)

    def internal_stamp(self) -> str:
        """`Store.internal_stamp` (this kind's), reused for `generation_ttl` seconds
        (`INTERNAL_STAMPS`)."""
        return INTERNAL_STAMPS.get(self._cache_store, self.store, self.project_id,
                                   self.generation_ttl, kind=self.kind)

    def _generation(self) -> str:
        """`Store.view_generation` (this kind's), reused for `generation_ttl` seconds
        (`GENERATIONS`)."""
        return GENERATIONS.get(self._cache_store, self.store, self.project_id,
                               self.generation_ttl, kind=self.kind)

    def _store_generation(self, store) -> str:
        """This kind's generation read through `store` now (RFI: today's call)."""
        if self.kind == RFI:
            return store.view_generation(self.project_id)
        return store.view_generation(self.project_id, self.kind)

    # ------------------------------------------------------------------ Try it (read-only)

    def condition_context(self) -> ConditionContext:
        """The project's condition context for an editor request (cached catalog)."""
        return self._conditions_context()

    def live_rfis(self) -> list[dict]:
        """Data of every live RFI, read once per data version (never mutate the rows)."""
        return self._live_at(self.store.get_rfi_data_version(self.project_id))

    def try_scope(self, cctx: ConditionContext, user) -> tuple[list[StoredRfi], bool]:
        """The rows in scope as a view request sees them, and whether that list is not the
        stored one (being updated for a new scope, or the scope can't be applied)."""
        scope = cproject.scope_predicate(self.store, self.project_id, cctx)
        rows, warnings = self._scope(cctx, user, scope)
        return rows, bool(warnings) or isinstance(scope, CompileError)

    def try_view_rows(self, view: dict, user, cctx: ConditionContext
                      ) -> tuple[list[dict], Compiled | None]:
        """The rows a draft filter or rule of `view` is tried on: the scope rows its base
        filter places in items or review (decision-first; rejected ones are left out; every
        scope row when it has no usable base filter), BEFORE its own saved filter and saved
        query (the draft replaces them). Also its compiled saved filter (None when it can't be
        used), for the delta. Never writes."""
        plan = self._plan(view, cctx, [])
        rows, _ = self._scope(cctx, user)
        decisions = (self.store.get_view_decisions(self.project_id, view["id"])
                     if plan.base is not None else {})
        out = []
        for rfi in rows:
            bucket, _ = self._place(rfi, plan, decisions)
            if bucket in ("items", "review"):
                out.append(rfi.data)
        return out, plan.filter

    def received_spec(self, cctx: ConditionContext) -> tuple[dict, str]:
        return self._received_spec(cctx)

    def _received_spec(self, cctx: ConditionContext) -> tuple[dict, str]:
        """The received-by definition and its current hash (`rfi_derived.received_def_hash`)."""
        defn = cproject.received_definition(self.store, self.project_id)
        return defn, cproject.received_hash_for(defn, cctx)

    def _conditions_ctx(self, *, project: dict | None = None, gen: str | None = None
                        ) -> tuple[dict, ConditionContext]:
        """The request context (as `_context`, with the v2 received definition) and the
        condition context, sharing one catalog read. Another kind: `_kind_conditions_ctx`
        (`gen`: the generation its rows are read at; RFIs ignore it)."""
        if self.kind != RFI:
            return self._kind_conditions_ctx(gen, project=project)
        ctx = self._base_context()
        cctx = self._conditions_context(ctx["catalog"])
        ctx["highlights"] = self._highlights(ctx["catalog"], cctx, project=project)
        ctx["received"] = self._received_spec(cctx)
        # the condition context read the people already: mention names reuse that read
        ctx["people"] = cctx.people_names
        return ctx, cctx

    def _live_rows(self, gen: str | None) -> list:
        """Every live table row of this (non-RFI) kind (one `SubmittalRow` per revision, with
        its `rev_*` values): from the row snapshot at `gen`'s rows part, else one bulk read."""
        if gen is not None:
            snap = self._snapshot(("gen", split_generation(gen)[0]))
            return [snap.rows[rid] for rid in snap.order]
        return [r for _, r, _ in _rows_versioned(self.store, self.project_id, self.kind,
                                                 None).values()]

    def _live_items(self, gen: str | None) -> list:
        """One item-level row per live item of this (non-RFI) kind (`Store.item_rows_live`;
        items without a revision row included). Never a table row: no `rev_*` values."""
        return self.store.item_rows_live(self.project_id, self.kind)

    def _live_facts(self, gen: str | None) -> list:
        """The party facts (`submittal_rows.row_facts`) of every live item of this kind: per
        row version from `PARTY_FACTS` over the table-row snapshot when `gen` is given (only
        new or changed rows are walked; an item's facts repeated on its revision rows are
        removed by the caller's union), plus the items without a revision row when the
        store counts some; else from one item-level read."""
        if gen is None:
            return [submittal_rows.row_facts(r) for r in self._live_items(None)]
        snap = self._snapshot(("gen", split_generation(gen)[0]))
        facts = PARTY_FACTS.facts(self._cache_store, self.project_id, self.kind, snap)
        health = coverage_counts(self.store, self._cache_store, self.project_id,
                                 generation_ttl=self.generation_ttl, gen=gen, kind=self.kind)
        if int(health.get("revision_rows_missing") or 0) > 0:
            have = {snap.rows[rid].item.id for rid in snap.order}
            facts = list(facts) + [submittal_rows.row_facts(r)
                                   for r in self._live_items(None) if r.item.id not in have]
        return facts

    def _kind_conditions_ctx(self, gen: str | None, *, project: dict | None = None
                             ) -> tuple[dict, ConditionContext]:
        """Another kind's request and condition contexts, from the store only: the kind's
        catalog and tag sets, the party names (`SubmittalNames`: people, the lookup lists,
        every live item's parties for the stable "Unnamed ..." numbering, NYA's stored parties
        `submittal_parties.stored_nya_parties`), the lookups (type / response words), the
        kind's highlights and whether only the connected person can be matched. Read once per
        generation (`_cached_ctx`); never a source. Everything but the party names comes from
        the generation's context part (`_kind_ctx_parts`): read again only when that part or
        the Pacific date moved, not on every row change."""
        catalog, cctx, lookups, state, setup, review_days, identity, highlights_ = (
            self._kind_ctx_parts(gen, project))
        names = submittal_rows.SubmittalNames.from_facts(
            people=cctx.people_names, lookups=lookups,
            facts=frozenset().union(*self._live_facts(gen)),
            nya=submittal_parties.parties_from_state(state) | setup,
            today=cctx.now_pt.astimezone(PT).date(), review_days=review_days)
        ctx = {
            "identity": identity,
            "user_id": identity.get("user_id") if identity else None,
            "catalog": catalog,
            "names": names,
            "names_key": submittal_rows.names_key(names),
            "review_days": review_days,
            "lookups": lookups,
            "people": cctx.people_names,
            # the source could not report NYA's company / role and setup adds none: only items
            # assigned to the connected person are matched (a notice, never silence)
            "company_unknown": (
                state.get("company_role_known") is False
                and not any(k in ("company", "role") for k, _ in setup)),
            "highlights": highlights_,
        }
        return ctx, cctx

    def _kind_ctx_parts(self, gen: str | None, project: dict | None) -> tuple:
        """The store reads of `_kind_conditions_ctx` other than the rows (catalog, condition
        context, lookups, kind state, setup parties, NYA review time, ACC identity,
        highlights). Every one is an input of the generation's context part
        (`Store.view_generation`) and the condition context reads only the Pacific date of
        its `now_pt`, so with `gen` they are reused while that part and the date are
        unchanged (a sync moves only the rows part); `gen` None = always read."""
        key = ((split_generation(gen)[1], self.now().astimezone(PT).date())
               if gen is not None else None)
        hit = self._kind_ctx_reads
        if key is not None and hit is not None and hit[0] == key:
            return hit[1]
        store, pid = self.store, self.project_id
        catalog = load_catalog(store, pid, self.kind)
        cctx = cproject.context(store, pid, catalog=catalog, now=self.now().astimezone(PT),
                                kind=self.kind)
        lookups = store.get_submittal_lookups(pid)
        # one read each of the kind state and the setup parties (NYA's parties = the stored
        # account parties | setup, as `submittal_parties.stored_nya_parties`)
        state = store.get_kind_state(pid, self.kind)
        setup = submittal_parties.setup_parties(store, pid)
        # business days (`review_time`: the saved `review_time:submittal`, else the old
        # `review_business_days:submittal`, else 21)
        raw_days = store.get_config(pid, review_time.config_key(self.kind))
        review_days = review_time.read(store, pid, self.kind).days
        if raw_days is not None and review_time.review_time(self.kind, raw_days).saved is False:
            log.warning("project %s: NYA review time %r invalid, using %d", pid, raw_days,
                        review_days)
        identity = store.get_acc_identity(pid)
        parts = (catalog, cctx, lookups, state, setup, review_days, identity,
                 self._highlights(catalog, cctx, project=project))
        if key is not None:
            self._kind_ctx_reads = (key, parts)
        return parts

    def _own_view(self, view_id, user) -> dict:
        """A saved view of this service's kind the user may see (shared, or their own
        private one); NotFound otherwise (others' private views are indistinguishable from
        unknown ones)."""
        view = (self.store.get_view_def(self.project_id, view_id)
                if isinstance(view_id, str) and view_id else None)
        if view is None or view.get("item_kind", "rfi") != self.kind:
            raise NotFound()
        if view.get("visibility") != "shared" and view.get("owner_key") != _owner_key(user):
            raise NotFound()
        return view

    def _alias(self, view) -> dict:
        """The old by-name routes: the shared view whose id is `view`, else whose name folds to
        it, else (for "INC3" spellings) the shared view named INC n; NotFound otherwise."""
        if not isinstance(view, str) or not view.strip():
            raise NotFound()
        shared = self.store.list_views(self.project_id, self.kind, None)
        for v in shared:
            if v["id"] == view:
                return v
        key = fold_name(view)
        for v in shared:
            if fold_name(v["name"]) == key:
                return v
        n = parse_view_increment(view)
        for v in shared if n is not None else ():
            if parse_view_increment(v["name"]) == n:
                return v
        raise NotFound()

    def _plan(self, view: dict, cctx: ConditionContext, warnings: list[str]) -> _ViewPlan:
        """Compile the view's base filter and filter once; a stored one that can't be used is
        skipped with a warning (the RFIs in scope still show)."""
        base = None
        if view.get("base_filter") is not None:
            got = compile_base(view["base_filter"], cctx, view_id=view.get("id"))
            if isinstance(got, CompileError):
                log.warning("view %s: review rules not applied: %s", view.get("id"),
                            "; ".join(got.messages))
                warnings.append(kind_text(WARN_BASE_SKIPPED, self.kind))
            else:
                base = got
        flt = compile_condition(view.get("filter"), cctx)
        if isinstance(flt, CompileError):
            log.warning("view %s: filter not applied: %s", view.get("id"),
                        "; ".join(flt.messages))
            warnings.append(kind_text(WARN_FILTER_SKIPPED, self.kind))
            flt = None
        return _ViewPlan(view, base, flt)

    def _scope(self, cctx: ConditionContext, user, scope=None
               ) -> tuple[list[StoredRfi], list[str]]:
        """The NYA-marked rows in scope for a request and the warning to show: the stored
        rows, or the in-process scope while the stored list is being updated; the last stored
        list when the scope can't be applied (only admins, who can fix it, are told).
        `scope`: the `scope_predicate` result the caller already has (else compiled here)."""
        got = scope if scope is not None else cproject.scope_predicate(
            self.store, self.project_id, cctx)
        if isinstance(got, CompileError):
            log.warning("project %s: scope not applied: %s", self.project_id,
                        "; ".join(got.messages))
            broken = [WARN_SCOPE_BROKEN] if getattr(user, "is_admin", False) else []
            return cproject.stored_marked_scope_rows(self.store, self.project_id), broken
        rows, stale = cproject.live_scope_rows(self.store, self.project_id, cctx, scope=got)
        return rows, [WARN_SCOPE_UPDATING] if stale else []

    def _scope_test(self, cctx: ConditionContext) -> Callable[[dict], bool]:
        """`data -> in scope` as `_scope` decides it (the stored list when the scope is broken)."""
        got = cproject.scope_predicate(self.store, self.project_id, cctx)
        if isinstance(got, CompileError):
            ids = self.store.scope_ids(self.project_id)
            return lambda data: data.get("id") in ids
        return got[0]

    def _kind_scope_test(self, cctx: ConditionContext) -> Callable[[Any], bool]:
        """Another kind: `item -> in scope` (the kind's scope over the stored record; the
        stored `in_scope` flag when the scope can't be used)."""
        got = cproject.scope_predicate(self.store, self.project_id, cctx, kind=self.kind)
        if isinstance(got, CompileError):
            return lambda item: bool(item.in_scope)
        fn = got[0]
        return lambda item: bool(fn(item.data or {}))

    def _kind_rules_current(self, cctx: ConditionContext):
        """(scope predicate result, scope current, involvement current) of another kind:
        current = the stored `item_kind_state` hash equals the one computed now. A kind whose
        scope was never saved stores no hash; its stored flags were written with the default
        ("every item") scope, so they are current while that is still the scope."""
        state = self.store.get_kind_state(self.project_id, self.kind)
        scope = cproject.scope_predicate(self.store, self.project_id, cctx, kind=self.kind)
        scope_ok = False
        if not isinstance(scope, CompileError):
            stored = state.get("scope_hash")
            scope_ok = scope[1] == stored or (stored is None and scope[1] == cproject.scope_hash(
                cproject.all_items(self.kind), cctx.tag_sets, cctx.catalog.version,
                cctx.connection_user_id))
        inv = cproject.involvement_predicate(self.store, self.project_id, cctx, kind=self.kind)
        inv_ok = not isinstance(inv, CompileError) and inv[1] == state.get("involvement_hash")
        return scope, scope_ok, inv_ok

    def _kind_group_rows(self, cctx: ConditionContext, user, group: str, gen: str | None
                         ) -> tuple[list, list[str], dict[int, int], dict | None]:
        """`_group_rows` of another kind (`SubmittalRow`s): scope and NYA parties current ->
        the store's group read and counts (`item_view_rows` / `item_group_counts`), or with
        `gen` the same from the kind's row snapshot with its versions; else every live item
        filtered here (the scope evaluated over the record, or the stored flags when it can't
        be used; the stored marks and groups, never evaluated here) with a warning."""
        want = VIEW_GROUPS.get(group)  # None = all three groups
        scope, scope_ok, inv_ok = self._kind_rules_current(cctx)
        if scope_ok and inv_ok:
            if gen is not None:
                snap = self._snapshot(("gen", split_generation(gen)[0]))
                return snap.view_rows(want), [], snap.group_counts(), snap.versions
            return (self.store.item_view_rows(self.project_id, self.kind, want), [],
                    self.store.item_group_counts(self.project_id, self.kind), None)
        warnings: list[str] = []
        if isinstance(scope, CompileError):
            log.warning("project %s: %s scope not applied: %s", self.project_id, self.kind,
                        "; ".join(scope.messages))
            if getattr(user, "is_admin", False):
                warnings.append(kind_text(WARN_SCOPE_BROKEN, self.kind))

            def in_scope(item) -> bool:
                return bool(item.in_scope)
        elif not scope_ok:
            warnings.append(kind_text(WARN_SCOPE_UPDATING, self.kind))
            fn = scope[0]

            def in_scope(item) -> bool:
                return bool(fn(item.data or {}))
        else:
            def in_scope(item) -> bool:
                return bool(item.in_scope)
        if not inv_ok:
            warnings.append(WARN_PARTIES_UPDATING.format(noun=self.spec.noun))
        counts = dict.fromkeys(VIEW_GROUPS.values(), 0)
        listed = []
        for r in self._live_rows(gen):  # table rows: each revision row's own mark and group
            if (r.rev_nya_first_seen_at is None or r.rev_view_group not in counts
                    or r.rev_ignored or not in_scope(r.item)):
                continue
            counts[r.rev_view_group] += 1
            if want is None or r.rev_view_group == want:
                listed.append(r)
        return listed, warnings, counts, None

    def _group_rows(self, cctx: ConditionContext, user, group: str, project: dict,
                    gen: str | None = None
                    ) -> tuple[list[StoredRfi], list[str], dict[int, int], dict | None]:
        """The listed rows of `group` (live, in scope, NYA-marked, not ignored: void or
        history-inaccessible RFIs are in no group), the warnings, the rows per stored group
        and the rows' versions (None when unknown). Scope and marks current -> the store's
        group read and its GROUP BY counts, or with `gen` the same from the project's row
        snapshot (`ROW_SNAPSHOTS`, refreshed incrementally: only rows written since are read
        again) with their versions; else the request's scope rows (`_scope`) split by their
        stored `view_group` (the marks are never evaluated here) with a warning, counted from
        that same list. Another kind: `_kind_group_rows`."""
        if self.kind != RFI:
            return self._kind_group_rows(cctx, user, group, gen)
        want = VIEW_GROUPS.get(group)  # None = all three groups
        scope = cproject.scope_predicate(self.store, self.project_id, cctx, project=project)
        scope_ok = (not isinstance(scope, CompileError)
                    and scope[1] == project.get("scope_hash"))
        inv = cproject.involvement_predicate(self.store, self.project_id, cctx)
        inv_ok = not isinstance(inv, CompileError) and inv[1] == project.get("involvement_hash")
        if scope_ok and inv_ok:
            if gen is not None:
                snap = self._snapshot(("gen", split_generation(gen)[0]))
                return snap.view_rows(want), [], snap.group_counts(), snap.row_versions()
            if rfi_rounds.enabled() and self.store.rfi_round_ids(self.project_id):
                # review rounds: every listed row, split by each round row's own group
                rows = _listed_round_rows(self.store.view_rows(self.project_id, None))
                counts = dict.fromkeys(VIEW_GROUPS.values(), 0)
                for r in rows:
                    if r.view_group in counts:
                        counts[r.view_group] += 1
                return ([r for r in rows if want is None or r.view_group == want], [], counts,
                        None)
            return (self.store.view_rows(self.project_id, want), [],
                    self.store.view_group_counts(self.project_id), None)
        rows, warnings = self._scope(cctx, user, scope)
        # void / private: in no group (as view_rows); a reopened RFI: its round rows
        rows = [x for r in rows if not r.ignored
                for x in (_listed_round_rows((r,)) if r.view_group is not None
                          and r.nya_first_seen_at is not None else (r,))]
        if isinstance(inv, CompileError):
            log.warning("project %s: received rule not usable, stored groups shown: %s",
                        self.project_id, "; ".join(inv.messages))
            if getattr(user, "is_admin", False):
                warnings.append(WARN_GROUPS_BROKEN)
        elif not inv_ok:
            warnings.append(WARN_GROUPS_UPDATING)
        counts = dict.fromkeys(VIEW_GROUPS.values(), 0)
        for r in rows:
            if r.view_group in counts:
                counts[r.view_group] += 1
        listed = [r for r in rows
                  if (r.view_group in counts if want is None else r.view_group == want)]
        return listed, warnings, counts, None

    def _group_payload(self, group: str, counts: dict[int, int], notices: bool,
                       gen: str | None = None) -> dict:
        """`group`, `groupCounts` (rows per group before classification), `coverage` (RFIs
        whose history is unread, outside "With NYA now" only; None when 0) and, for managers,
        `notices` (marked RFIs gone from ACC, closed RFIs waiting for a detail refresh, live RFIs
        in no group: written by older code, missing from every group until re-synced). Void
        RFIs and RFIs NYA's ACC account can't see are ignored: in no count and no notice."""
        by_key = {k: int(counts.get(g, 0)) for k, g in VIEW_GROUPS.items()}
        by_key["all"] = sum(by_key.values())
        out: dict[str, Any] = {"group": group, "groupCounts": by_key, "coverage": None}
        unconfirmed = self._rounds_unconfirmed(gen)
        if unconfirmed:  # every viewer: kept in "With NYA now" until the log confirms them
            out["roundsUnconfirmed"] = unconfirmed
        if group == DEFAULT_GROUP and not notices:
            return out
        if gen is None:
            health = self.store.view_health(self.project_id)
        else:  # a whole-project aggregate: once per generation (`HEALTH_CACHE`)
            health = coverage_counts(self.store, self._cache_store, self.project_id,
                                     generation_ttl=self.generation_ttl, gen=gen)
        unread = int(health.get("history_unread") or 0)
        if group != DEFAULT_GROUP and unread > 0:
            out["coverage"] = {"historyUnread": unread}
        if notices:
            out["notices"] = {"goneFromAcc": int(health.get("gone_from_acc") or 0),
                              "detailWaiting": int(health.get("detail_waiting") or 0),
                              "ungrouped": int(health.get("ungrouped") or 0)}
            if gen is not None:  # the client re-reads the RFIs in no view only when it moves
                out["viewStamp"] = hashlib.sha1(
                    repr(self._ctx_key(gen, "unlisted")).encode()).hexdigest()[:16]
        return out

    def _rounds_unconfirmed(self, gen: str | None) -> int:
        """Reopened RFIs whose current round only the sync saw (`Store.rfi_rounds_health`,
        not confirmed by the activity log yet): they stay in "With NYA now", not answered,
        until it is. RFI views with review rounds on only; once per generation
        (`ROUNDS_HEALTH_CACHE`) when the caller read one."""
        if self.kind != RFI or not rfi_rounds.enabled():
            return 0
        if gen is None:
            got = self.store.rfi_rounds_health(self.project_id)
        else:
            got = ROUNDS_HEALTH_CACHE.get(
                (id(self._cache_store), self.project_id, gen),
                lambda: self.store.rfi_rounds_health(self.project_id), self._cache_store)
        return int(got.get("unsplit") or 0)

    def _kind_group_payload(self, group: str, counts: dict[int, int], notices: bool,
                            gen: str | None, ctx: dict) -> dict:
        """`_group_payload` of another kind, from `Store.item_health` (once per generation,
        `HEALTH_CACHE`): `coverage` = `{"detailUnread": n}` while live items were not read in
        detail yet (everyone, every group: the first read is still running); for managers
        `notices` = gone from the source, detail reads failing, only the connected person
        matched; `noticeTexts` = the words of each one this user is shown. Ignored items
        (void, draft, refused) are in none of them."""
        by_key = {k: int(counts.get(g, 0)) for k, g in VIEW_GROUPS.items()}
        by_key["all"] = sum(by_key.values())
        out: dict[str, Any] = {"group": group, "groupCounts": by_key, "coverage": None}
        if gen is None:
            health = self.store.item_health(self.project_id, self.kind)
        else:
            health = coverage_counts(self.store, self._cache_store, self.project_id,
                                     generation_ttl=self.generation_ttl, gen=gen,
                                     kind=self.kind)
        noun = self.spec.noun_plural.lower()
        texts: list[str] = []
        unread = int(health.get("detail_unread") or 0)
        if unread > 0:
            out["coverage"] = {"detailUnread": unread}
            if self.kind == item_kinds.SUBMITTAL:
                texts.append(f"{_count_noun(unread, self.kind)} not read in full yet: their "
                             "earlier revisions are not listed")
            else:
                texts.append(f"{_count_noun(unread, self.kind)} not read yet")
        missing = int(health.get("revision_rows_missing") or 0)
        if missing > 0:
            out["coverage"] = {**(out["coverage"] or {}), "revisionRowsMissing": missing}
            texts.append(f"{_count_noun(missing, self.kind)} not listed yet: the next sync "
                         "adds their revision rows")
        if notices:
            gone = int(health.get("gone") or 0)
            failing = int(health.get("detail_failing") or 0)
            company_unknown = bool(ctx.get("company_unknown"))
            out["notices"] = {"goneFromAcc": gone, "detailFailing": failing,
                              "companyUnknown": company_unknown}
            if failing > 0:
                texts.append(f"{_count_noun(failing, self.kind)} could not be read from ACC")
            if gone > 0:
                texts.append(f"{_count_noun(gone, self.kind)} NYA took part in are gone "
                             "from ACC")
            if company_unknown:
                texts.append(f"Only {noun} assigned to the connected person are matched; add "
                             "NYA's company or role in setup")
        out["noticeTexts"] = texts
        return out

    def _place(self, rfi: StoredRfi, plan: _ViewPlan,
               decisions: dict[str, ViewDecision]) -> tuple[str | None, dict]:
        """Base-filter bucketing, decision-first (a view without a usable base filter lists every
        RFI under `items`). Returns (bucket or None = not shown, meta). Another kind's
        signature carries its revision (`submittal_rules.signature_suffix`): a new review round
        makes an earlier decision stale."""
        data = rfi.data
        if self.kind == RFI and rfi.round_view is not None:
            # every round row of an RFI places alike: label rules, signature and the one
            # decision (per RFI, keyed by the bare id) read the RFI's own data
            data = rfi.round_view.rfi_data
        meta = {"signature": None, "decision": None, "decisionVersion": None,
                "decisionStale": False, "matchedBy": "", "reason": ""}
        base = plan.base
        if base is None:
            if plan.filter is not None:
                meta.update(plan.filter.explain(rfi.data))
            return "items", meta
        sig = base.signature(data)
        if self.kind != RFI:
            sig += submittal_rules.signature_suffix(rfi.revision)
        meta["signature"] = sig
        where = base.bucket(data)
        if where is not None:
            meta.update((base.include if where == "include" else base.review).explain(data))
        # the table row's id (a submittal: its row key, the memo's key too; `data["id"]` is the
        # record's submittal id)
        rid = data.get("id") if self.kind == RFI else ITEM_ACCESS[self.kind].id(rfi)
        d = decisions.get(rid)
        fresh = d is not None and d.signature is not None and d.signature == sig
        decided = self._decision_first(meta, d, fresh, where is not None)
        if decided is not None:
            return decided, meta
        if where is None:
            return None, meta
        return ("items" if where == "include" else "review"), meta

    def get_view_rows(self, view_id, user, q: str = "", fields=None,
                      group: str | None = DEFAULT_GROUP, notices: bool = False,
                      nya_full: bool = False) -> dict:
        """A saved view's rows: the view payload plus `viewId`, `hasReview` and `increment` (N
        for a view named "INC N", else None). `q` is applied as typed. Others' private views and
        unknown ids -> NotFound; unknown group -> ValueError("invalid_group"). Only the rows of
        `group` (GROUP_KEYS, default "With NYA now"), plus `group`, `groupCounts`, `coverage`
        and (when `notices`) `notices` (`_group_payload`). `nya_full`: Notes values whole
        (the export), else cut to a preview (`internal_overlay.overlay`)."""
        t0 = time.perf_counter()
        group = _group_key(group)
        # read first: whatever is read after it is at least as new, so a result cached under
        # it is never older than the generation it is filed under
        gen = self._generation()
        project = self.store.get_project(self.project_id) or {}  # read once per request
        cproject.effective_mode(project)  # logs a row still on a retired mode
        view = self._own_view(view_id, user)
        return self._view_rows(view, user, parse_query(q), fields, t0=t0, project=project,
                               group=group, notices=notices, gen=gen, nya_full=nya_full)

    def unlisted_rfis(self, gen: str | None = None) -> dict:
        """The RFIs NYA took part in (marked, in scope, not ignored: every group's rows) that
        no shared view lists, in any bucket (included, needs review or rejected), as
        `{"count": n, "rfis": [{id, number, title}]}` by RFI number, the first
        `UNLISTED_LIST_MAX` listed (`count` is exact). RFIs still waiting for their detail are
        left out (no view shows them yet). Once per view generation and Pacific date
        (`UNLISTED_CACHE`, like the coverage counts; one computation at a time per key), and
        then only the RFIs changed since are evaluated again (`UNLISTED_MEMOS`); never
        writes. `gen`: the generation the caller already read (the pre-warm)."""
        if gen is None:
            gen = self._generation()
        key = (id(self._cache_store), self.project_id, self._ctx_key(gen, "unlisted"))
        return UNLISTED_CACHE.get(key, lambda: self._unlisted(gen), self._cache_store)

    def _unlisted(self, gen: str) -> dict:
        t0 = time.perf_counter()
        project = self.store.get_project(self.project_id) or {}
        ctx, cctx = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(project=project)))
        plans = []
        for view in self.store.list_views(self.project_id, "rfi", None):
            if view.get("visibility") != "shared":
                continue
            plan = self._plan(view, cctx, [])
            decisions = (self.store.get_view_decisions(self.project_id, view["id"])
                         if plan.base is not None else {})
            plans.append((plan, decisions, parse_query(view.get("query"))))
        rows, _, _, versions = self._group_rows(cctx, None, "all", project, gen)
        # the membership memo: the views, rules and context are in the context part (any
        # change starts it over); an RFI's row version and its decisions in every view are
        # its row key (a decision or a sync re-evaluates only the RFIs it touched)
        memo = (UNLISTED_MEMOS.get((id(self._cache_store), self.project_id),
                                   self.memo_context(gen, ctx, cctx), self._cache_store)
                if versions is not None else None)
        remember = []
        evaluated = 0
        out = []
        # a reopened RFI is listed when any of its round rows is (one entry per RFI)
        found: dict[str, tuple[StoredRfi, bool]] = {}
        for rfi in rows:
            if not rfi.has_detail:
                continue
            bare = rfi.data.get("id")
            if found.get(bare, (None, False))[1]:
                continue
            rid = _rfi_row_id(rfi)
            listed = _MISS
            rkey = None
            if memo is not None and rid and versions.get(rid) is not None:
                rkey = (versions[rid], tuple(
                    None if (d := decisions.get(bare)) is None
                    else (d.decision, d.version, d.signature)
                    for _, decisions, _ in plans))
                listed = memo.get(rid, rkey)
            if listed is _MISS:
                evaluated += 1
                listed = any(self._listed(rfi, plan, decisions, saved)
                             for plan, decisions, saved in plans)
                if rkey is not None:
                    remember.append((rid, rkey, listed))
            found[bare] = (found.get(bare, (rfi, False))[0], bool(listed))
        for bare, (rfi, listed) in found.items():
            if listed:
                continue
            data = rfi.round_view.rfi_data if rfi.round_view is not None else rfi.data
            out.append({"id": str(bare or ""),
                        "number": str(data.get("customIdentifier") or ""),
                        "title": str(data.get("title") or "")})
        if memo is not None:
            memo.put_many(remember, versions)
        out.sort(key=lambda r: (r["number"] == "", r["number"]))
        log.debug("project %s: RFIs in no view: %d of %d, %.1f ms (%d evaluated)",
                  self.project_id, len(out), len(rows),
                  (time.perf_counter() - t0) * 1000.0, evaluated)
        return {"count": len(out), "rfis": out[:UNLISTED_LIST_MAX]}

    def _listed(self, rfi: StoredRfi, plan: _ViewPlan, decisions: dict,
                saved: list[str]) -> bool:
        """Whether the view lists `rfi` (any bucket): `_select(...) is not None` without
        `terms`, minus the explanations and, for an undecided RFI, the evidence signature
        (membership only: the RFIs-in-no-view check)."""
        data = rfi.data
        if plan.filter is not None and not plan.filter.matches(data):
            return False
        if plan.base is not None:
            rid = data.get("id") if self.kind == RFI else ITEM_ACCESS[self.kind].id(rfi)
            if rid in decisions:  # decision-first: as the view places it
                if self._place(rfi, plan, decisions)[0] is None:
                    return False
            elif plan.base.bucket(rfi.round_view.rfi_data if self.kind == RFI
                                  and rfi.round_view is not None else data) is None:
                return False
        return matches_query(data, saved, self.kind)

    def _select(self, rfi: StoredRfi, plan: _ViewPlan, decisions: dict, saved: list[str],
                terms: list[str]) -> tuple[str, dict] | None:
        """One RFI through the view: filter -> base filter (decision-first, `_place`) -> saved
        query -> `terms`. (bucket, meta) when listed, None when not."""
        if plan.filter is not None and not plan.filter.matches(rfi.data):
            return None
        bucket, meta = self._place(rfi, plan, decisions)
        if bucket is None or not matches_query(rfi.data, saved, self.kind):
            return None
        # an RFI's review-round row also matches its label ("4487.1 (reopened)", `_rfi_hay`)
        if terms and not (matches_query(rfi.data, terms, self.kind)
                          if self.kind == RFI and rfi.round_view is None
                          else _terms_match(ITEM_ACCESS[self.kind].hay(rfi), terms)):
            return None
        return bucket, meta

    def dashboard_view(self, view_id: str | None, user) -> dict | None:
        """The saved view a dashboard request is scoped to (None: project scope). Others'
        private views and unknown ids -> NotFound (`_own_view`); cheap, called before any
        cache lookup."""
        if view_id is None:
            return None
        return self._own_view(view_id, user)

    def dashboard_members(self, view: dict | None, user, gen: str, *,
                          snapshot: bool = True) -> DashboardInput:
        """What the dashboard counts, read from the store: the "All" group rows (live, in
        scope, NYA-marked, not ignored) with their versions and the project-wide group
        counts, the cached request context, and with a view its compiled plan, decisions and
        saved query (the per-RFI `_select` is the caller's, for memo misses only). `gen`: the
        generation the caller read before `dashboard_view` (never read here). Never touches
        `GROUP_CACHE` or `ROW_MEMOS`. `snapshot` False (the firm builder): rows read directly
        from the store (no `ROW_SNAPSHOTS` get or put; versions None, so no memo)."""
        project = self.store.get_project(self.project_id) or {}
        cproject.effective_mode(project)  # logs a row still on a retired mode
        ctx, cctx = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(project=project)))
        warnings = self._base_warnings(ctx)
        plan = None
        decisions: dict = {}
        saved: list[str] = []
        if view is not None:
            plan = self._plan(view, cctx, warnings)
            if plan.base is not None:
                decisions = self.store.get_view_decisions(self.project_id, view["id"])
            saved = parse_query(view.get("query"))
        rows, scope_warnings, counts, versions = self._group_rows(
            cctx, user, "all", project, gen if snapshot else None)
        warnings += scope_warnings
        return DashboardInput(rows=rows, versions=versions, decisions=decisions, plan=plan,
                              saved=saved, ctx=ctx, cctx=cctx, warnings=warnings, view=view,
                              gen=gen, group_counts=dict(counts))

    def _build_group(self, view: dict, user, terms: list[str], fields, ctx: dict,
                     cctx: ConditionContext, *, saved_query: bool, project: dict | None,
                     group: str | None, gen: str | None = None,
                     memo: _RowMemo | None = None) -> _GroupResult:
        """The view's rows before per-user state: scope / group rows -> view filter -> base
        filter (decision-first) -> saved query -> `terms`, each built with `newState` None,
        sorted per bucket (RFI number, newest first). `gen`: group rows from the row snapshot
        (`_group_rows`). `memo` (a cacheable build without `terms`): an RFI whose row version
        and decision are those of its memo entry reuses the entry's result (listed or not,
        bucket, row); only the others are evaluated (and remembered)."""
        warnings = self._base_warnings(ctx)
        plan = self._plan(view, cctx, warnings)
        counts_by_group = versions = None
        if group is None and self.kind != RFI:  # another kind: every listed item ("all")
            rfis, scope_warnings, _, _ = self._group_rows(cctx, user, "all", project or {})
        elif group is None:
            rfis, scope_warnings = self._scope(cctx, user)
        else:
            if project is None:
                project = self.store.get_project(self.project_id) or {}
            rfis, scope_warnings, counts_by_group, versions = self._group_rows(
                cctx, user, group, project, gen)
        if versions is None or terms:
            memo = None  # rows without versions (stale scope fallback): evaluated afresh
        acc = ITEM_ACCESS[self.kind]
        sub = self.kind != RFI
        # another kind: a row is wrapped (`_SubmittalItem`: the shared path reads engine data)
        # only when evaluated; a memo hit reads its row key and detail flag off the row
        names = ctx["names"] if sub else None
        warnings += scope_warnings
        decisions = (self.store.get_view_decisions(self.project_id, view["id"])
                     if plan.base is not None else {})
        saved = parse_query(view.get("query")) if saved_query else []

        pending = 0
        pending_items: set = set()  # another kind: unread items, each once (not per row)
        results: list = []  # per row: _Placed, None (not listed) or _MISS (evaluate)
        keys: dict[int, tuple] = {}  # position -> (rfi id, row key) to remember
        todo: list[int] = []
        memo_get = memo.get if memo is not None else None
        vget = versions.get if memo is not None else None
        dget, acc_id = decisions.get, acc.id
        for i, rfi in enumerate(rfis):
            if sub:
                item = rfi.item
                if not item.has_detail:
                    pending_items.add(item.id)
                rid = rfi.row_key or _SubmittalItem(rfi, names).id  # no row key: raises
            else:
                if not rfi.has_detail:
                    pending_items.add(rfi.data.get("id"))  # once per RFI (round rows)
                rid = acc_id(rfi)
            got = _MISS
            if memo_get is not None and rid and (version := vget(rid)) is not None:
                # RFI decisions are per RFI (the bare id), never per round row
                d = dget(rid if sub else rfi.data.get("id"))
                rkey = (version, None if d is None else (d.decision, d.version, d.signature))
                got = memo_get(rid, rkey)
                if got is _MISS:
                    keys[i] = (rid, rkey)
            results.append(got)
            if got is _MISS:
                todo.append(i)
        shown: list[tuple[int, Any, str, dict]] = []
        for i in todo:
            results[i] = None
            rfi = _SubmittalItem(rfis[i], names) if sub else rfis[i]
            got = self._select(rfi, plan, decisions, saved, terms)
            if got is not None:
                shown.append((i, rfi, *got))
        pending += len(pending_items)
        derived = self._derived([rfi for _, rfi, _, _ in shown], fields, ctx)
        for i, rfi, bucket, meta in shown:
            results[i] = _Placed(acc.hay(rfi), acc.when(rfi), bucket,
                                 self._row(rfi, meta, None, fields, ctx, derived),
                                 acc.order(rfi))
        if memo is not None:
            memo.put_many(((rid, rkey, results[i]) for i, (rid, rkey) in keys.items()),
                          versions)
        placed = [p for p in results if p is not None]
        # one stable sort of every bucket at once: a bucket's rows keep the order a sort of
        # that bucket alone gives (and so does any subset of them, e.g. after `q`)
        if self.kind == RFI:  # one RFI's round rows: the current (highest) round first
            placed.sort(key=lambda p: (str(p.row.get("customIdentifier") or ""),
                                       p.row.get("round") or 1), reverse=True)
        else:  # numbered first, newest number first; unnumbered last
            placed.sort(key=_PLACED_ORDER, reverse=True)
        return _GroupResult(placed, pending, warnings, counts_by_group, len(rfis), ctx,
                            evaluated=len(todo), reused=len(rfis) - len(todo))

    def _ctx_key(self, gen: str, kind) -> tuple:
        """What a cached request context depends on besides the store (`gen`): the Pacific date
        ("today" of date conditions)."""
        return (gen, kind, self.now().astimezone(PT).date())

    def _cached_ctx(self, gen: str | None, kind, build: Callable[[], Any]):
        """`build()` (a request context), reused while `gen` and `_ctx_key` are unchanged
        (one entry per kind); `gen` None = always built."""
        if gen is None:
            return build()
        key = self._ctx_key(gen, kind)
        hit = self._ctx_cache.get(kind)
        if hit is not None and hit[0] == key:
            return hit[1]
        value = build()
        self._ctx_cache[kind] = (key, value)
        return value

    def _row_memo(self, view: dict, fields, saved_query: bool, gen: str, ctx: dict, cctx: ConditionContext) -> _RowMemo:
        """The view's per-RFI results (`ROW_MEMOS`). Its key holds everything of the build
        that is not per RFI and not in the store (view, fields, saved query, overrides); its
        context everything a result depends on besides the RFI's own row, derived row and
        decision: the view generation's context part (views, settings, rules, catalog,
        people, config, project row, ACC identity: any write to them starts the memo over),
        the Pacific date the results are computed with (`cctx.now_pt`'s, the date of the
        cached context: never the clock's now, which may be past midnight already) and both
        catalogs of the request (the conditions one holds
        Discipline / Category values read from every RFI)."""
        key = _kind_key(id(self._cache_store), self.project_id, view["id"],
                        fields if not isinstance(fields, list) else tuple(fields), saved_query,
                        kind=self.kind)
        return ROW_MEMOS.get(key, self.memo_context(gen, ctx, cctx), self._cache_store)

    def memo_context(self, gen: str, ctx: dict, cctx: ConditionContext, *,
                     dated: bool = True) -> tuple:
        """A per-RFI memo's context (`_row_memo`; the dashboard's memo starts from it): the
        generation's context part, the Pacific date of the cached context (None when not
        `dated`: membership that never depends on the date) and both catalogs. Another kind
        adds the hash of its resolved party names and NYA's parties (`names_key`): a name or
        NYA-party change re-evaluates every row, nothing else of its rows part does."""
        out = (split_generation(gen)[1],
               cctx.now_pt.astimezone(PT).date() if dated else None,
               ctx["catalog"], cctx.catalog)
        if self.kind != RFI:
            out += (ctx["names_key"],)
        return out

    def _group_cache_key(self, view: dict, user, group: str | None, fields, saved_query: bool,
                         gen: str | None) -> tuple | None:
        """The `GROUP_CACHE` key of a group build (`fields` already without `nya:` keys);
        None when not cacheable (no generation or no group)."""
        if gen is None or group is None:
            return None
        return (id(self._cache_store), self.project_id, view["id"], group,
                fields if not isinstance(fields, list) else tuple(fields), saved_query,
                bool(getattr(user, "is_admin", False)), self._ctx_key(gen, "group"))

    def group_items(self, view: dict, user, group: str = DEFAULT_GROUP) -> GroupItems | None:
        """The listed RFIs (included + needs review, never rejected) of a saved view's group,
        exactly as the table shows them: the group is built (or found) through
        `_group_result` with the rows route's arguments (no terms, the saved query, the
        view's enabled columns as `fields`), so an open table makes this a cache hit. Each
        item is the `StoredRfi` of the row snapshot the group was built from, with the
        "Received by NYA" the column shows (one derived read). `built`: hit | incremental |
        full. None ("Preparing") while another build of the group is still running after
        `GROUP_BUILD_WAIT_SECONDS`: never counted from another row set. RFI views only
        (ValueError("rfi_only"))."""
        if self.kind != RFI:
            raise ValueError("rfi_only")
        group = _group_key(group)
        gen = self._generation()  # first: see get_view_rows
        project = self.store.get_project(self.project_id) or {}
        fields, _ = split_fields(self._parse_fields(column_keys(view.get("columns")) or None))
        key = self._group_cache_key(view, user, group, fields, True, gen)
        if GROUP_CACHE.get(key) is None and GROUP_CACHE.building(key):
            deadline = time.monotonic() + GROUP_BUILD_WAIT_SECONDS
            while GROUP_CACHE.building(key) and time.monotonic() < deadline:
                time.sleep(0.02)
            if GROUP_CACHE.get(key) is None and GROUP_CACHE.building(key):
                return None
        built, fresh, _ = self._group_result(view, user, [], fields, saved_query=True,
                                             project=project, group=group, gen=gen)
        how = "hit" if not fresh else "incremental" if built.reused else "full"
        ids = [p.row.get("id") for p in built.placed if p.bucket in ("items", "review")]
        _, cctx = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(project=project, gen=gen)))
        rows, _, _, _ = self._group_rows(cctx, user, group, project, gen)
        by_id = {_rfi_row_id(r): r for r in rows}
        missing = [i for i in ids if i not in by_id]
        if missing:  # the snapshot and the group disagree: say so, never count other rows
            log.warning("view %s group %s: %d listed RFI(s) not in the row snapshot",
                        view["id"], group, len(missing))
        listed = [i for i in ids if i in by_id]
        bare = sorted({by_id[i].data.get("id") for i in listed})
        derived = self.store.get_rfi_derived(self.project_id, bare) if bare else {}
        spec = built.ctx.get("received")
        items = [people_tally.TallyItem(
            by_id[i], self._round_received(
                by_id[i], derived.get(by_id[i].data.get("id")) or {}, spec), row_id=i)
            for i in listed]
        user_id = built.ctx.get("user_id")
        ball = people_tally.Ball(
            user_id=user_id, conditions_since=built.ctx.get("conditions_since"),
            earlier_accounts=frozenset(a for a in self.store.nya_seen_accounts(self.project_id)
                                       if a and a != user_id),
            overdue_by=built.ctx.get("overdue_by") or review_time.OVERDUE_BY_DEFAULT,
            review_time=built.ctx.get("review_time"))
        return GroupItems(items, how, list(built.warnings), ball)

    def _group_result(self, view: dict, user, terms: list[str], fields, *, saved_query: bool,
                      project: dict | None, group: str | None,
                      gen: str | None, foreground: bool = True
                      ) -> tuple[_GroupResult | None, bool, bool]:
        """(the built group (`fields` parsed), built here (False: cached or, for a pre-warm,
        skipped), cacheable). Cached in `GROUP_CACHE` under `gen` for a group without `terms`;
        one build per key at a time: a request finding the same key being
        built (by a pre-warm or another request) waits for it up to
        `GROUP_BUILD_WAIT_SECONDS`, then at most one waiter builds it too
        (`GroupResultCache.take_fallback`). `foreground` False (a pre-warm): never waits, and
        skips (None) a key someone else builds or that can't be cached; it is not counted in
        `FOREGROUND_BUILDS`. `nya:` keys of `fields` are dropped first (internal column
        values are overlaid per request, never built or cached)."""
        fields, _ = split_fields(fields)
        key = self._group_cache_key(view, user, group, fields, saved_query, gen)
        built = GROUP_CACHE.get(key) if key is not None else None
        if built is not None:
            return built, False, True
        if not foreground and key is not None and GROUP_CACHE.building(key):
            return None, False, True  # someone builds it: nothing to pre-warm
        # the context build reads the changed rows into the row snapshot (another kind: every
        # row on a cold start): decoded payloads too, so the collector pauses as for the build
        with GC_PAUSE:
            ctx, cctx = self._cached_ctx(gen, "conditions", lambda: (
                self._conditions_ctx(project=project, gen=gen)))
        cache = key is not None and not terms
        # a cacheable build reuses the per-RFI results of the view's earlier builds
        memo = self._row_memo(view, fields, saved_query, gen, ctx, cctx) if cache else None

        def build() -> _GroupResult:
            if not foreground:
                with GC_PAUSE:
                    return self._build_group(view, user, [], fields, ctx, cctx,
                                             saved_query=saved_query, project=project,
                                             group=group, gen=gen, memo=memo)
            with FOREGROUND_BUILDS, GC_PAUSE:
                return self._build_group(view, user, [] if cache else terms, fields, ctx,
                                         cctx, saved_query=saved_query, project=project,
                                         group=group, gen=gen, memo=memo)

        if not cache:
            if not foreground:
                return None, False, False
            return build(), True, False

        def build_and_put(flight: _Flight) -> _GroupResult:
            try:
                result = build()
                GROUP_CACHE.put(key, self._cache_store, result)
                return result
            finally:
                GROUP_CACHE.release(key, flight)

        start = time.monotonic()
        while True:
            built = GROUP_CACHE.get(key)
            if built is not None:
                return built, False, True
            flight, mine = GROUP_CACHE.claim(key)
            if mine:
                return build_and_put(flight), True, True
            if not foreground:
                return None, False, True
            left = GROUP_BUILD_WAIT_SECONDS - (time.monotonic() - start)
            if left > 0 and flight.done.wait(left):
                continue  # cached, or every build of it failed: look again
            if GROUP_CACHE.take_fallback(key, flight):  # the first to give up builds too
                return build_and_put(flight), True, True
            flight.done.wait(GROUP_BUILD_WAIT_MAX_SECONDS)  # the others wait for either

    def _prewarm_service(self) -> ViewService:
        """This service reading through `prewarm_store` (results cached under this service's
        store); itself without one. Used by one pre-warm thread at a time."""
        if self.prewarm_store is None or self.prewarm_store is self.store:
            return self
        if self._prewarm_view is None:
            sib = ViewService(self.prewarm_store, self.project_id, now=self.now, kind=self.kind)
            sib._cache_store = self._cache_store
            sib._catalog_owner = self
            self._prewarm_view = sib
        return self._prewarm_view

    def entry_groups(self) -> list[tuple[str, list[str] | None, str]]:
        """The project's entry point as (view id, fields, group): the default group of the
        view the UI opens when none is remembered (its first shared view, as `list_views`
        orders them), with the fields the UI asks it with (the view's enabled columns, None
        when it has none). [] when the project has no shared view. Read through
        `prewarm_store`."""
        svc = self._prewarm_service()
        shared = svc.store.list_views(self.project_id, self.kind, None)
        if not shared:
            return []
        first = shared[0]
        return [(first["id"], column_keys(first.get("columns")) or None, DEFAULT_GROUP)]

    def prewarm_group(self, view_id: str, user, fields, group: str, *,
                      saved_query: bool = True, health: bool = False) -> bool:
        """Build (and cache) a saved view's group as `get_view_rows` does, without any
        per-user state, at the current view generation, through `prewarm_store`; True if
        built, False if already cached or being built elsewhere. `health` (an entry-point group): also the project's coverage
        counts managers' requests add (`HEALTH_CACHE`) and the RFIs no shared view lists
        (`UNLISTED_CACHE`). NotFound: the view is gone."""
        svc = self._prewarm_service()
        gen = svc._store_generation(svc.store)  # first: see get_view_rows
        project = svc.store.get_project(self.project_id) or {}
        view = svc._own_view(view_id, user)
        _, built, _ = svc._group_result(
            view, user, [], svc._parse_fields(fields), saved_query=saved_query,
            project=project, group=group, gen=gen, foreground=False)
        if health:
            coverage_counts(svc.store, self._cache_store, self.project_id,
                            generation_ttl=self.generation_ttl, gen=gen, kind=self.kind)
            if self.kind == RFI:
                svc.unlisted_rfis(gen)  # managers' "RFIs in no view" notice, same generation
        return built

    def _suggest(self, out: dict[str, list[dict]], nya_keys: list[str], gen: str,
                 columns_stamp: str) -> None:
        """Auto-fill suggestions (`autofill.suggestions`) on the rows' person-written cells of
        rule columns, from the view's row snapshot (never a view input). A failure leaves the
        rows without suggestions (logged): the table still loads."""
        from backend import autofill

        try:
            snap = self._snapshot(("gen", split_generation(gen)[0]))
            autofill.suggestions(
                self.store, self.project_id, [r for b in out.values() for r in b], nya_keys,
                lambda ids: {i: (snap.versions[i], snap.rows[i]) for i in ids
                             if i in snap.rows}, columns_stamp=columns_stamp)
        except Exception:  # noqa: BLE001 - suggestions are extra; the rows still answer
            log.exception("view rows %s: auto-fill suggestions not computed", self.project_id)

    def _view_rows(self, view: dict, user, terms: list[str], fields, *,
                   saved_query: bool = True, t0: float | None = None,
                   project: dict | None = None,
                   group: str | None = None, notices: bool = False,
                   gen: str | None = None, nya_full: bool = False) -> dict:
        """`group` None: every scope row.
        `gen` (`Store.view_generation`, read before anything else of the request): the
        request context and, for a group, the built group (`GROUP_CACHE`) are reused while it
        is unchanged; None = built from the store."""
        t0 = time.perf_counter() if t0 is None else t0
        fields, nya_keys = split_fields(self._parse_fields(fields))
        built, fresh, _ = self._group_result(
            view, user, terms, fields, saved_query=saved_query, project=project, group=group,
            gen=gen)
        if self.prewarm is not None and gen is not None and group is not None and not terms:
            self.prewarm.note(self, view["id"], user, fields, group, saved_query=saved_query)
        ctx = built.ctx
        warnings = list(built.warnings)
        last = self.store.get_last_seen(self.project_id, user.oid, view["id"])

        out: dict[str, list[dict]] = {b: [] for b in BUCKETS}
        new = updated = 0
        lowered = [t.lower() for t in terms]
        cutoff, state_since = self._new_state_cutoff(last), self._new_state_since
        with GC_PAUSE:  # thousands of row copies: no full collection over the whole heap
            for p in built.placed:
                if lowered and not any(t in p.hay for t in lowered):
                    continue
                state = state_since(*p.when, cutoff)
                new += state == "new"
                updated += state == "updated"
                out[p.bucket].append({**p.row, "newState": state})
        internal: dict = {}
        overlay_ms = 0.0
        if nya_keys:
            # the stamp first: an edit committed between the two reads leaves this payload's
            # stamp different from the next refresh's, so the tab reloads once
            internal["internalStamp"] = self.internal_stamp()
            # live updates: the cursor the stream catches up from (server time, taken before
            # the values are read) and the column definitions this answer was built with
            internal["internalReadAt"] = self.now().astimezone(timezone.utc).isoformat()
            internal["internalColumnsStamp"] = self.store.internal_columns_stamp(
                self.project_id, self.kind)
            t_ov = time.perf_counter()
            # Person labels of the ids these rows carry (`{}` when none; absent = no keys)
            internal["internalPeople"] = overlay(
                self.store, self.project_id, view, out, nya_keys,
                preview=None if nya_full else NOTES_PREVIEW)
            overlay_ms = (time.perf_counter() - t_ov) * 1000.0
            if self.kind == RFI and gen is not None:
                self._suggest(out, nya_keys, gen, internal["internalColumnsStamp"])

        sync = self._sync_warnings(warnings, user, ctx, built.pending)
        base = view.get("base_filter")
        duration_ms = (time.perf_counter() - t0) * 1000.0
        # group cache: hit (cached), incremental (built reusing per-RFI results) or full
        how = ("hit" if not fresh else "incremental" if built.reused else "full")
        # the counter carries every build; the line only full or slow ones (log volume)
        level = (logging.DEBUG if how in ("hit", "incremental")
                 and duration_ms < SLOW_VIEW_BUILD_MS else logging.INFO)
        obs.record_view_build(how, duration_ms)
        log.log(level, "view %s group %s: %d in scope, %.1f ms (%s: %d evaluated, %d reused)%s",
                 view["id"], group or "-", built.in_scope, duration_ms, how,
                 built.evaluated if fresh else 0, built.reused if fresh else built.in_scope,
                 f", {len(nya_keys)} internal, {overlay_ms:.1f} ms overlay" if nya_keys else "")
        counts_by_group = built.counts_by_group
        if counts_by_group is None:
            extra = {}
        elif self.kind == RFI:
            extra = self._group_payload(group, counts_by_group, notices, gen)
        else:
            extra = {"kind": self.kind,
                     **self._kind_group_payload(group, counts_by_group, notices, gen, ctx)}
        if self.kind != RFI and "review_days" in ctx:
            # the N of every row's `nyaReviewDue` (same build): the export header reads it
            extra["meta"] = {"reviewBusinessDays": ctx["review_days"]}
        elif (self.kind == RFI and "review_time" in ctx
              and (self._wants(fields, INC3_LOG_FIELD, star=False)
                   or self._wants(fields, NYA_REVIEW_FIELD, star=False))):
            # the review time these rows' due dates were built with (same build): the INC 3
            # log export writes its due header from it ("Due (+7 days)" by default)
            extra["meta"] = {"reviewTime": review_time.to_meta(ctx["review_time"])}
        return {
            "view": view["name"],
            "viewId": view["id"],
            "increment": parse_view_increment(view["name"]),
            "hasReview": base_has_review(base),
            "generatedAt": self.now().isoformat(),
            **out,
            "warnings": warnings,
            "sync": sync,
            "counts": {"items": len(out["items"]), "review": len(out["review"]),
                       "rejected": len(out["rejected"]), "new": new, "updated": updated},
            "flagDefs": ctx["highlights"].defs,
            **extra,
            **internal,
            "durationMs": duration_ms,  # for Server-Timing; not part of the view contract
        }

    # ------------------------------------------------------------------ one RFI (detail panel)

    @staticmethod
    def _custom_field(field, label: str, value) -> dict:
        out = {"label": label, "value": value}
        if field.unnamed:
            out["unnamed"] = True  # the panel marks it: an admin can name it in setup
        if field.type == "date":
            out["type"] = "date"  # "YYYY-MM-DD"; the panel shows the app's date format
        if field.name_source == "manual":
            out["nameSource"] = "manual"  # typed by an admin: shown as typed (no sentence case)
        return out

    def find_items(self, text) -> list[dict]:
        """This kind's live items by typed number. RFI: `find_rfis`. Another kind: numbered,
        live, not ignored items (`Store.find_submittals_by_number`: exact number, then prefix,
        then title) as `{id, number, title, state, group, match}` (state in the app's words;
        group the view group key it is listed under ("with_nya" | "open_other" | "closed"),
        None when NYA never took part; match "exact" | "prefix" | "title"); unnumbered items
        are never found. Bad text -> ValueError("bad_number")."""
        if self.kind == RFI:
            return self.find_rfis(text)
        value = str(text or "").strip()
        if value.startswith("#"):
            value = value[1:].strip()
        if not value or len(value) > ITEM_NUMBER_MAX:
            raise ValueError("bad_number")
        q = value.lower()
        out = []
        hits = self.store.find_submittals_by_number(self.project_id, value)
        marks = (self.store.submittal_revision_marks(self.project_id, [s.id for s in hits])
                 if hits else {})
        for s in hits:
            num = (s.number or "").lower()
            match = "exact" if num == q else "prefix" if num.startswith(q) else "title"
            # the newest revision row NYA took part in that is in a group (a draft current
            # row is not: an earlier marked row is), else the current row (group None)
            revs = marks.get(s.id) or {}
            inaccessible = s.inaccessible_at is not None
            marked = [r for r, m in revs.items() if m.get("nya_first_seen_at") is not None
                      and m.get("view_group") is not None
                      and not submittal_revisions.row_ignored(
                          s.state, inaccessible, bool(m.get("is_current")))]
            current = [r for r, m in revs.items() if m.get("is_current")]
            group = None
            if marked:
                rev = max(marked)
                group = _GROUP_KEY_OF.get(revs[rev].get("view_group"))
            elif current:
                rev = max(current)
            else:
                rev = submittal_revisions.current_revision(s.revision, None)[0]
            out.append({"id": submittal_revisions.row_key(s.id, rev), "number": s.number or "",
                        "revision": rev,
                        "revisionLabel": submittal_revisions.submittal_revision_label(
                            s.number, rev),
                        "title": s.title or "",
                        "state": submittal_rows.state_word(s.state), "group": group,
                        "match": match})
        return out

    def item_detail(self, item_id: str, *, project: dict | None = None,
                    view: dict | None = None) -> dict:
        """One stored item of this kind for the detail panel; the store only (never a
        source). RFI: `rfi_detail`. Another kind: any live item of the project (unknown,
        other-project, deleted or ignored (void, draft, refused by the source) -> NotFound,
        as they are in no group) as `submittal_rows.detail` (the row,
        every revision with its steps and tasks, the files; names, never ids) plus
        `involvement` (`{"source": "list" | "detail", "since"}` of a NYA-marked item)."""
        if self.kind == RFI:
            return self.rfi_detail(item_id, project=project)
        if not isinstance(item_id, str) or not item_id:
            raise NotFound()
        try:  # a row key (one revision row) or a bare submittal id (its current row)
            sid, _ = submittal_revisions.parse_row_key(item_id)
        except ValueError:
            raise NotFound() from None
        row = self.store.get_submittal_row(self.project_id, item_id)
        if row is None or row.item.deleted_at is not None or (
                row.rev_ignored if row.row_key else row.item.ignored):
            raise NotFound()
        gen = self._generation()
        ctx, _ = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(project=project, gen=gen)))
        derived = self.store.get_submittal_derived(self.project_id, sid) or {}
        files = derived.get("files")
        out = submittal_rows.detail(row, ctx, files if isinstance(files, list) else None)
        marks = self.store.submittal_revision_marks(self.project_id, [sid]).get(sid) or {}
        # listed: marked and grouped; with `view` (the panel's view), also listed by that view
        # (`listed_in_view`: scope, filter, base), as carry-forward and the cell writes judge
        rows = []
        for r, m in sorted(marks.items()):
            key = submittal_revisions.row_key(sid, r)
            listed = m.get("nya_first_seen_at") is not None and m.get("view_group") is not None
            if listed and view is not None:
                listed = self.listed_in_view(view, key)
            rows.append({"id": key, "revision": r, "listed": listed})
        out["revisionRows"] = rows
        # the revision row's own mark (an item without a revision row yet: the item's)
        since = (row.rev_nya_first_seen_at if row.row_key
                 else derived.get("nya_first_seen_at"))
        out["involvement"] = (
            {"source": derived.get("nya_seen_source") or "list", "since": since.isoformat()}
            if since is not None else None)
        return out

    def find_rfis(self, text) -> list[dict]:
        """Live RFIs of this project by typed number (any status, in a view or not; the store's
        `find_rfis_by_number` rule): `{id, number, title, status, match}`, status in the app's
        words. The id is only for opening the detail panel. Bad text -> ValueError."""
        number = check_rfi_number(text)
        return [{"id": row.data.get("id"),
                 "number": str(row.data.get("customIdentifier") or ""),
                 "title": str(row.data.get("title") or ""),
                 "status": status_words(row.data.get("status")),
                 "match": kind}
                for kind, row in self.store.find_rfis_by_number(self.project_id, number)]

    def rfi_detail(self, rfi_id: str, *, project: dict | None = None) -> dict:
        """One stored RFI of this project for the detail panel; the store only (never ACC).
        Any non-deleted RFI of the project (the table scope is a filter, not a permission);
        unknown, other-project or deleted -> NotFound. Custom attributes come back only as
        labelled `customFields` (no ids; an unnamed one as "Unnamed field N" with
        `"unnamed": true`, a date one with `"type": "date"`); people stay ACC user ids for the
        frontend's lookup names, like the table. `activity` / `comments` (synced ACC activity
        log and comments, None until a sync read them) are id-free: their people, locations,
        type and custom attributes are resolved here (`backend.history`)."""
        focus = 1
        if rfi_id:
            try:  # a round row's key opens its RFI on that round (`rfi_rounds.row_key`)
                rfi_id, focus = rfi_rounds.parse_row_key(rfi_id)
            except ValueError:
                raise NotFound() from None
        rfi = self.store.get_rfi(self.project_id, rfi_id) if rfi_id else None
        if rfi is None or rfi.deleted_at is not None:
            raise NotFound()
        data = rfi.data
        reads = _ReadOnce(self.store)  # the catalog and this method share the rfi_types read
        catalog = self._catalog(reads)
        option_map = catalog.option_display_labels()
        dates = catalog.date_keys()
        locations = reads.get_locations(self.project_id)
        flat = flatten_custom_attributes(data, locations, options=option_map, dates=dates)
        attr_ids = [a.get("id") for a in data.get("customAttributes") or []
                    if isinstance(a, dict) and a.get("id")]
        values = {aid: flat.pop(aid) for aid in attr_ids if aid in flat}
        labels = catalog.attribute_labels()
        shown = [key for key in self._detail_order(catalog) if key in values]
        types = reads.get_config(self.project_id, "rfi_types") or {}
        type_name = str(types.get(data.get("rfiTypeId")) or "").strip() or None
        extra = self.store.get_rfi_derived(self.project_id, [rfi_id]).get(rfi_id) or {}
        cctx = self._conditions_context(catalog)
        received = self._received(data, extra, self._received_spec(cctx))
        files = display_files(extra)
        history = self.store.get_rfi_history(self.project_id, rfi_id)
        # the condition context read the people already (`store.get_people`)
        people = cctx.people_names
        _name_mentions(flat, people)
        # awaiting NYA (`highlight_data`: "With NYA now" + `nya_ball.ball_state`, the
        # dashboard's / tally's / "is overdue" gate): the panel's due chips show only then
        from backend.conditions.engine import NYA_AWAITING_KEY
        ball_ctx = {"user_id": cctx.connection_user_id,
                    "conditions_since": self.store.conditions_since(self.project_id)}
        awaiting = bool(self.highlight_data(rfi, received, None, ball_ctx)[NYA_AWAITING_KEY])
        answerers = nya_parties.answerers(cctx.nya, cctx.connection_user_id)
        responded = (inc3_log.first_response_at(data, received, answerers)
                     if received is not None else None)
        # review rounds: the rounds (words and times, no ids) and the round the row opened;
        # its own Received / Responded by NYA, and awaiting only on the current round
        rounds_out = None
        if rfi.rounds and rfi_rounds.enabled():
            rounds_out = rfi_rounds.summary(rfi.rounds, data.get("customIdentifier"))
            # a current round only the sync saw counts as not answered until the log confirms
            unconfirmed = rfi_rounds.current_unconfirmed(rfi.rounds)
            for r in rounds_out:  # each round's own Responded by NYA (round 1: the RFI's received)
                got = (received if r["round"] == 1
                       else rfi_rounds.round_from_iso(r["receivedByNyaAt"]))
                if r["round"] == 1 and received is not None:
                    r["receivedByNyaAt"] = received.isoformat()
                end = rfi_rounds.round_from_iso(r["endsAt"])
                at = (None if unconfirmed and r["isCurrent"]
                      else rfi_rounds.round_responded(data, got, end, answerers))
                r["respondedByNyaAt"] = at.isoformat() if at else None
            row = round_row(rfi, rfi_rounds.row_key(rfi_id, focus)) if focus else None
            if row is not None and row.round_view is not None:
                rv = row.round_view
                if rv.round_no > 1:
                    received = rv.received
                responded = (None if rv.answer_unknown
                             else rfi_rounds.round_responded(data, received, rv.end, answerers))
                awaiting = (awaiting or (rv.answer_unknown and rfi.view_group == 1)
                            ) and rv.is_current
            elif focus != 1:
                raise NotFound()
            elif unconfirmed:  # the plain row (no round marked yet): not answered either
                responded = None
        elif focus != 1:
            raise NotFound()
        timeline_ctx = {"people": people, "locations": locations,
                        "types": types, "attr_labels": labels, "option_map": option_map,
                        "date_keys": dates}
        return {
            # None = not read by a sync yet; names resolved here (no ids in the payload)
            "activity": activity_timeline(history.get("activity"), timeline_ctx),
            "comments": comment_list(history.get("comments"), people),
            "rfi": flat,
            "typeName": type_name,
            # unnamed fields under their neutral label, marked so the panel can say so
            "customFields": [self._custom_field(catalog.field(aid), labels[aid], values[aid])
                             for aid in shown],
            "receivedByNyaAt": received.isoformat() if received else None,
            "respondedByNyaAt": responded.isoformat() if responded else None,
            # True only while "With NYA now" and NYA has not answered this round: the
            # panel's due chips (overdue / due today / due in) show only then
            "nyaAwaiting": awaiting,
            # "NYA due (calculated)": Received by NYA + the project's RFI review time
            "nyaReviewDue": self.review_due_iso(
                received, review_time.read(self.store, self.project_id, RFI)),
            # None = no files stored (folder not read by a sync yet); [] = read, no files.
            # Shown names: ACC's real name of a file stored under an internal one, never an
            # id-only name ("Attachment N")
            "attachmentNames": [f["name"] for f in files] if files is not None else None,
            # with the opaque ref the per-file download takes, the response a file was
            # attached to (`responseId`, matches `rfi.responses[].id`) and who added it when
            "attachments": ([{"name": f["name"], "ref": f["ref"], "kind": f["kind"],
                              "responseId": f["responseId"],
                              "addedBy": people.get(f["createdBy"]) if f["createdBy"] else None,
                              "addedAt": f["createdAt"]} for f in files]
                            if files is not None else None),
            "hasDetail": rfi.has_detail,
            # why the RFI is in the views: NYA's first sighting (current data or history)
            "involvement": self._involvement(extra),
            # a reopened RFI (two or more review rounds): every round and the one this panel
            # opened on (absent otherwise: one round, today's payload)
            **({"rounds": rounds_out, "focusRound": focus} if rounds_out else {}),
        }

    @staticmethod
    def _involvement(extra: dict) -> dict | None:
        """`{"source": "current" | "history", "since": iso}` of a NYA-marked RFI, else None."""
        since = extra.get("nyaFirstSeenAt")
        if isinstance(since, str):
            since = parse_ts(since)
        if since is None:
            return None
        source = extra.get("nyaSeenSource")
        return {"source": source if source in ("current", "history") else "current",
                "since": since.isoformat()}

    # ------------------------------------------------------------------ mutations

    def decide(self, view, rfi_id: str, decision: str | None, expected_version: int | None,
               signature: str, user, *, project: dict | None = None) -> dict:
        """The by-name decision route: aliases to the view (`decide_view`). `project` is
        unused (kept for the route's call)."""
        return self._decide_view(self._alias(view), rfi_id, decision, expected_version,
                                 signature, user)

    def decide_view(self, view_id, rfi_id: str, decision: str | None,
                    expected_version: int | None, signature: str, user, *,
                    project: dict | None = None, view: dict | None = None) -> dict:
        """Accept / Reject (None = clear) on a saved view with a review pile; written to the
        view's decisions only. Conflict(current row, bucket) when the expected version is
        stale. `view`: the definition the route already read and checked (`stored_view`)."""
        if view is None:
            view = self._own_view(view_id, user)
        return self._decide_view(view, rfi_id, decision, expected_version, signature, user)

    def _kind_decide_view(self, view: dict, item_id: str, decision: str | None,
                          expected_version: int | None, signature: str, user) -> dict:
        """`_decide_view` of another kind: the item's own row is locked and read
        (`decide_view_atomic(kind=...)`, `SubmittalRow`), and `evaluate` builds the same
        engine data as the group build (the generation's cached names, NYA's stored parties):
        listed = not deleted, NYA-marked, not ignored, in scope, matching the view filter and
        placed by its base filter; signature = base signature + `|rev:N`."""
        gen = self._generation()
        ctx, cctx = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(gen=gen)))
        plan = self._plan(view, cctx, [])
        if plan.base is None:
            raise ValueError("review_rules_unusable")
        base = plan.base
        in_scope = self._kind_scope_test(cctx)
        names = ctx["names"]

        def evaluate(row: SubmittalRow | None) -> tuple[str | None, bool]:
            if row is None:
                return None, decision is None
            item = row.item
            data = submittal_rows.engine_data(row, names)
            # the revision row's own mark and ignore rule (a table row: always a row key)
            listed = (item.deleted_at is None and bool(row.row_key)
                      and row.rev_nya_first_seen_at is not None
                      and not row.rev_ignored and in_scope(item)
                      and (plan.filter is None or plan.filter.matches(data))
                      and base.bucket(data) is not None)
            sig = base.signature(data) + submittal_rules.signature_suffix(row.revision_no)
            return sig, listed or decision is None

        try:
            self.store.decide_view_atomic(self.project_id, view["id"], item_id, decision,
                                          expected_version, signature, evaluate,
                                          f"{user.oid}|{user.upn}", kind=self.kind)
        except Conflict:
            row, bucket, people = self._current_view(plan, item_id, user, ctx, in_scope)
            raise Conflict(row, bucket, people) from None
        row, bucket, people = self._current_view(plan, item_id, user, ctx, in_scope)
        return {"row": row, "bucket": bucket, "internalPeople": people}

    def _decide_view(self, view: dict, rfi_id: str, decision: str | None,
                     expected_version: int | None, signature: str, user) -> dict:
        if not base_has_review(view.get("base_filter")):
            raise ValueError("no_review_pile")
        if self.kind != RFI:
            return self._kind_decide_view(view, rfi_id, decision, expected_version, signature,
                                          user)
        # a round row decides for its RFI (decisions are per RFI, user decision 2026-12-09);
        # the answer is the clicked row
        row_id = rfi_id
        try:
            rfi_id, _ = rfi_rounds.parse_row_key(rfi_id)
        except ValueError:
            raise Conflict(None, None, {}) from None
        ctx, cctx = self._conditions_ctx()
        plan = self._plan(view, cctx, [])
        if plan.base is None:
            raise ValueError("review_rules_unusable")
        base = plan.base
        in_scope = self._scope_test(cctx)

        def evaluate(rfi: StoredRfi | None) -> tuple[str | None, bool]:
            if rfi is None:
                return None, decision is None
            data = rfi.data
            listed = (rfi.deleted_at is None and rfi.nya_first_seen_at is not None
                      and in_scope(data)
                      and (plan.filter is None or plan.filter.matches(data))
                      and base.bucket(data) is not None)
            return base.signature(data), listed or decision is None

        try:
            self.store.decide_view_atomic(self.project_id, view["id"], rfi_id, decision,
                                          expected_version, signature, evaluate,
                                          f"{user.oid}|{user.upn}")
        except Conflict:
            row, bucket, people = self._current_view(plan, row_id, user, ctx, in_scope)
            raise Conflict(row, bucket, people) from None
        row, bucket, people = self._current_view(plan, row_id, user, ctx, in_scope)
        return {"row": row, "bucket": bucket, "internalPeople": people}

    def _current_view(self, plan: _ViewPlan, rfi_id: str, user, ctx: dict,
                      in_scope: Callable[[dict], bool]
                      ) -> tuple[dict | None, str | None, dict[str, dict]]:
        """The current full row and bucket of one RFI in a saved view, or (None, None) (also
        for an RFI NYA never took part in: not listed in any group), plus the response's
        `internalPeople` (the overlay's labels of the Person ids on the row; `{}` when
        none). Another kind: `_kind_current_view`."""
        if self.kind != RFI:
            return self._kind_current_view(plan, rfi_id, user, ctx, in_scope)
        try:  # a round row: its RFI, then the row (`round_row`)
            bare, _ = rfi_rounds.parse_row_key(rfi_id)
        except ValueError:
            return None, None, {}
        rfi = self.store.get_rfi(self.project_id, bare)
        if (rfi is None or rfi.deleted_at is not None or rfi.nya_first_seen_at is None
                or not in_scope(rfi.data)):
            return None, None, {}
        rfi = round_row(rfi, rfi_id)
        if rfi is None or rfi.nya_first_seen_at is None:
            return None, None, {}
        if plan.filter is not None and not plan.filter.matches(rfi.data):
            return None, None, {}
        view_id = plan.view["id"]
        decisions = self.store.get_view_decisions(self.project_id, view_id)
        bucket, meta = self._place(rfi, plan, decisions)
        if bucket is None:
            return None, None, {}
        last = self.store.get_last_seen(self.project_id, user.oid, view_id)
        derived = self._derived([rfi], "*")
        row = self._row(rfi, meta, self._new_state(rfi, last), "*", ctx, derived)
        keys = [k for k in column_keys(plan.view.get("columns")) if parse_key(k)]
        # plain values: both callers encode with jsonable_encoder
        people = (overlay(self.store, self.project_id, plan.view, {bucket: [row]}, keys,
                          raw=False) if keys else {})
        return row, bucket, people

    def _kind_current_view(self, plan: _ViewPlan, item_id: str, user, ctx: dict,
                           in_scope: Callable[[Any], bool]
                           ) -> tuple[dict | None, str | None, dict[str, dict]]:
        """`_current_view` of another kind, from `Store.get_submittal_row` (one joined read;
        never the bare record) evaluated on its engine data. A row key only: a bare id or a
        malformed key is never listed."""
        row = self._table_row(item_id)
        if row is None:
            return None, None, {}
        item = row.item
        if (item.deleted_at is not None or row.rev_nya_first_seen_at is None
                or row.rev_ignored or not in_scope(item)):
            return None, None, {}
        sub = _SubmittalItem(row, ctx["names"])
        if plan.filter is not None and not plan.filter.matches(sub.data):
            return None, None, {}
        view_id = plan.view["id"]
        decisions = self.store.get_view_decisions(self.project_id, view_id)
        bucket, meta = self._place(sub, plan, decisions)
        if bucket is None:
            return None, None, {}
        last = self.store.get_last_seen(self.project_id, user.oid, view_id)
        out = self._row(sub, meta, self._new_state(sub, last), "*", ctx)
        keys = [k for k in column_keys(plan.view.get("columns")) if parse_key(k)]
        # plain values: both callers encode with jsonable_encoder
        people = (overlay(self.store, self.project_id, plan.view, {bucket: [out]}, keys,
                          raw=False) if keys else {})
        return out, bucket, people

    def _table_row(self, item_id) -> SubmittalRow | None:
        """The table row of a row key (`get_submittal_row`); a bare id, a malformed key or an
        unknown row -> None."""
        try:
            _, rev = submittal_revisions.parse_row_key(item_id)
        except ValueError:
            return None
        if rev is None:
            return None
        row = self.store.get_submittal_row(self.project_id, item_id)
        return row if row is not None and row.row_key else None

    def _kind_listed_in_view(self, view: dict, item_id: str) -> bool:
        """`listed_in_view` of another kind: the item's row (`get_submittal_row`), the cached
        context and plan, its engine data through scope, filter and base filter. A row key
        only (the revision row's own mark and group); a bare id is never listed."""
        row = self._table_row(item_id)
        if row is None:
            return False
        item = row.item
        if (item.deleted_at is not None or row.rev_nya_first_seen_at is None
                or row.rev_view_group is None or row.rev_ignored):
            return False
        gen = self._generation()
        ctx, cctx = self._cached_ctx(gen, "conditions", lambda: (
            self._conditions_ctx(gen=gen)))
        key = (view["id"], view.get("version"), self._ctx_key(gen, "plan"))
        hit = self._listed_plans.get(key)
        if hit is None:
            hit = (self._plan(view, cctx, []), self._kind_scope_test(cctx))
            self._listed_plans[key] = hit
            while len(self._listed_plans) > LISTED_PLANS_MAX:
                self._listed_plans.popitem(last=False)
        else:
            self._listed_plans.move_to_end(key)
        plan, in_scope = hit
        if not in_scope(item):
            return False
        sub = _SubmittalItem(row, ctx["names"])
        if plan.filter is not None and not plan.filter.matches(sub.data):
            return False
        d = self.store.get_view_decision(self.project_id, view["id"], item_id)
        bucket, _ = self._place(sub, plan, {item_id: d} if d is not None else {})
        return bucket is not None

    def listed_in_view(self, view: dict, rfi_id: str) -> bool:
        """Whether `rfi_id` is in the view's "All" group (the NYA value write rule): live,
        NYA-marked, grouped, not ignored (void, draft, private), in scope, matching the view
        filter and placed by its base filter (any bucket, rejected included). Cheap on a warm
        project: the cached generation and context, the plan compiled once per view version
        and context, the RFI row and one decision lookup. Another kind:
        `_kind_listed_in_view`."""
        if self.kind != RFI:
            return self._kind_listed_in_view(view, rfi_id)
        try:  # a round row (`rfi_rounds.row_key`): listed by its own mark and group
            bare, _ = rfi_rounds.parse_row_key(rfi_id)
        except ValueError:
            return False
        rfi = self.store.get_rfi(self.project_id, bare)
        if (rfi is None or rfi.deleted_at is not None or rfi.nya_first_seen_at is None
                or rfi.view_group is None or rfi.ignored):
            return False
        rfi = round_row(rfi, rfi_id)
        if rfi is None or rfi.nya_first_seen_at is None or rfi.view_group is None:
            return False
        gen = self._generation()
        ctx, cctx = self._cached_ctx(gen, "conditions", lambda: self._conditions_ctx())
        key = (view["id"], view.get("version"), self._ctx_key(gen, "plan"))
        hit = self._listed_plans.get(key)
        if hit is None:
            hit = (self._plan(view, cctx, []), self._scope_test(cctx))
            self._listed_plans[key] = hit
            while len(self._listed_plans) > LISTED_PLANS_MAX:
                self._listed_plans.popitem(last=False)
        else:
            self._listed_plans.move_to_end(key)
        plan, in_scope = hit
        # scope is per RFI (its own data); the view filter reads the row (a round's overlay)
        if not in_scope(rfi.round_view.rfi_data if rfi.round_view is not None else rfi.data):
            return False
        if plan.filter is not None and not plan.filter.matches(rfi.data):
            return False
        d = self.store.get_view_decision(self.project_id, view["id"], bare)
        bucket, _ = self._place(rfi, plan, {bare: d} if d is not None else {})
        return bucket is not None

    def mark_seen(self, view, user, cutoff: Any, *, project: dict | None = None) -> dict:
        """By name; visits are keyed by the aliased view's id. Returns `_set_seen`'s answer
        (what Undo needs)."""
        return self._set_seen(self._seen_key(view, user, project=project), user, cutoff)

    def mark_seen_view(self, view_id, user, cutoff: Any, *, view: dict | None = None) -> dict:
        """A saved view's "mark all seen", keyed by its id (others' private views NotFound).
        `view`: the definition the route already read and checked (`stored_view`)."""
        if view is None:
            view = self._own_view(view_id, user)
        return self._set_seen(self._seen_key(view_id, user, saved=view), user, cutoff)

    def undo_seen(self, view, user, cutoff: Any, previous: Any, *,
                  project: dict | None = None, saved: dict | None = None) -> bool:
        """Undo of "mark all seen": the mark goes back to `previous` (None = no mark) only if
        it is still exactly `cutoff` (the stored value the mark call returned). False = it
        moved since (nothing written). ValueError: unparsable times or previous >= cutoff."""
        at = parse_ts(cutoff)
        if at is None:
            raise ValueError("cutoff required")
        before = None
        if previous is not None:
            before = parse_ts(previous)
            if before is None:
                raise ValueError("previous must be a time or null")
            if before >= at:
                raise ValueError("previous must be earlier than cutoff")
        key = self._seen_key(view, user, project=project, saved=saved)
        return self.store.undo_last_seen(self.project_id, user.oid, key, cutoff=at,
                                         previous=before)

    def _seen_key(self, view, user, *, project: dict | None = None,
                  saved: dict | None = None) -> str:
        """The visit key of a view: a saved view's id; by name, the aliased view's id. Mark and
        undo both use it, so they never differ."""
        if saved is not None:
            return saved["id"]
        return self._alias(view)["id"]

    def _set_seen(self, key: str, user, cutoff: Any) -> dict:
        """`cutoff`: the mark actually stored (never moved back), `previous`: the mark before
        (None = none), `undoable`: this call moved the mark (only then is Undo offered)."""
        cutoff = parse_ts(cutoff)
        if cutoff is None:
            raise ValueError("cutoff required")
        previous, stored = self.store.set_last_seen(self.project_id, user.oid, key,
                                                    min(cutoff, self.now()))
        return {"previous": previous.isoformat() if previous is not None else None,
                "cutoff": stored.isoformat(),
                "undoable": previous is None or stored > previous}
