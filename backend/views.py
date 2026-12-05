"""View service: builds increment views from the store only (never calls ACC).

Rows are classified at read time; shared Accept/Reject decisions are applied first
("decision-first bucketing"), then the query filter, newState, field picking and sorting.

`legacy` mode (the project's `conditions_mode`, read per request) is today's INC 1-6 code,
unchanged. `conditions` mode serves saved views: scope rows -> base filter (decision-first on
the view's decisions) -> view filter -> saved query -> `q`; the old by-name routes alias to the
shared view of that id or name. `shadow` serves legacy and, sampled, compares it with the
same-named view's conditions result (counted per project, never raising).
"""
from __future__ import annotations

import gc
import logging
import math
import random
import re
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend import flags as flag_rules
from backend import highlights, inc3_log
from backend.attachments import display_files
from backend.activity import received_fallback
from backend.catalog import Catalog, default_source, load_catalog
from backend.catalog_legacy import LEGACY_VERSION
from backend.conditions import project as cproject
from backend.conditions.engine import Compiled, CompiledBase, compile_base
from backend.conditions.engine import compile as compile_condition
from backend.conditions.fields import PT, with_value_lists
from backend.conditions.history import received_value
from backend.conditions.model import CompileError, ConditionContext
from backend.classify import classify, collect_evidence, evidence_signature
from backend.conditions.presets import column_keys
from backend.conditions.tags import parse_view_increment
from backend.errors import Conflict, NotFound
from backend.history import activity_timeline, comment_list, replace_mentions
from backend.named_fields import increment_field
from backend.fields import (
    ROW_META,
    custom_field_order,
    flatten_custom_attributes,
    matches_query,
    parse_query,
    pick_fields,
    search_text,
    strip_increment_terms,
)
from backend.rfi_columns import extract_columns, parse_ts
from backend.acc.fields import STATUS_OPTIONS
from backend.store import (GROUP_KEYS, PREWARM_RECENT_KEY, STALE_INCREMENTAL_SECONDS,
                           VIEW_GROUPS, Decision,
                           StoredRfi, ViewDecision, check_rfi_number, fold_name, is_candidate,
                           split_generation)

log = logging.getLogger(__name__)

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
DEFAULT_GROUP = "with_nya"

SHADOW_RATE = 0.2       # share of legacy view requests compared in `shadow` mode
SHADOW_MAX_LINES = 20   # differences kept in the shadow record's `last.lines`
_BUCKET_WORDS = {"items": "included", "review": "to review", "rejected": "rejected",
                 None: "not listed"}
_INC_VIEW_ID = re.compile(r"^inc-([1-6])$")


NEW_WINDOW = timedelta(hours=24)

# Derived fields computed only when requested (`fields`); they need per-RFI derived data.
RECEIVED_FIELD = "receivedByNyaAt"
INC3_LOG_FIELD = "inc3Log"
# NYA's first response at/after "Received by NYA" (`inc3_log.first_response_at`); a table
# column only, never a condition field (`acc.fields.VIEW_ONLY_KEYS`)
RESPONDED_FIELD = "respondedByNyaAt"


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


LIVE_ROWS_MAX_PROJECTS = 2
LIVE_ROWS = LiveRowsCache(LIVE_ROWS_MAX_PROJECTS)  # process-wide, shared by every ViewService


class _Snapshot:
    """Every live RFI row of one project (`Store.rfi_rows_versioned`) with its row version
    and `in_scope`, ids in byte order (as the store orders them). Never mutated once built;
    the rows (and their data) are shared with the next snapshot when unchanged."""

    __slots__ = ("versions", "rows", "in_scope", "order")

    def __init__(self, got: dict[str, tuple[str, StoredRfi, bool]]):
        self.versions = {rid: v for rid, (v, _, _) in got.items()}
        self.rows = {rid: r for rid, (_, r, _) in got.items()}
        self.in_scope = frozenset(rid for rid, (_, _, sc) in got.items() if sc)
        self.order = sorted(got, key=lambda rid: rid.encode("utf-8"))

    def live_data(self) -> list[dict]:
        """`Store.list_rfis`: the data of every live row, id order."""
        return [self.rows[rid].data for rid in self.order]

    def _listed(self, r: StoredRfi, rid: str) -> bool:
        # `Store.view_rows`: in scope, NYA-marked, grouped, not ignored (live: every row here)
        return (rid in self.in_scope and r.nya_first_seen_at is not None
                and r.view_group is not None and not r.ignored)

    def view_rows(self, group: int | None) -> list[StoredRfi]:
        """`Store.view_rows(group)` from the snapshot."""
        out = []
        for rid in self.order:
            r = self.rows[rid]
            if self._listed(r, rid) and (group is None or r.view_group == group):
                out.append(r)
        return out

    def group_counts(self) -> dict[int, int]:
        """`Store.view_group_counts` from the snapshot."""
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        for rid in self.order:
            r = self.rows[rid]
            if self._listed(r, rid) and r.view_group in out:
                out[r.view_group] += 1
        return out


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

    def get(self, store, key_store, project_id: str, token) -> _Snapshot:
        key = (id(key_store), project_id)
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
            snap = self._refresh(store, project_id, old)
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

    def _refresh(self, store, project_id: str, old: _Snapshot | None) -> _Snapshot:
        if old is None:
            self.reads["full"] += 1
            return _Snapshot(store.rfi_rows_versioned(project_id, None))
        versions = store.rfi_versions(project_id)
        changed = [rid for rid, v in versions.items() if old.versions.get(rid) != v]
        if not changed and len(versions) == len(old.versions):
            self.reads["none"] += 1
            return old
        if len(changed) > max(self.full_min, self.full_share * len(versions)):
            self.reads["full"] += 1
            return _Snapshot(store.rfi_rows_versioned(project_id, None))
        self.reads["partial"] += 1
        fetched = store.rfi_rows_versioned(project_id, changed) if changed else {}
        got: dict[str, tuple[str, StoredRfi, bool]] = {}
        for rid in versions:
            if rid in fetched:
                got[rid] = fetched[rid]
            elif rid in old.rows and rid not in changed:
                got[rid] = (old.versions[rid], old.rows[rid], rid in old.in_scope)
            # else: changed and gone (deleted) since the listing: dropped
        return _Snapshot(got)

    def clear(self) -> None:
        with self._mu:
            self._items.clear()
            self._locks.clear()


ROW_SNAPSHOTS = RowSnapshotCache(LIVE_ROWS_MAX_PROJECTS)  # process-wide


_MISS = object()


class _RowMemo:
    """One saved view's per-RFI build results (`_Placed`, or None = not listed) under one
    context key (`ViewService._memo_context`): rfi id -> (row key, result). A row key is the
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

    def get(self, key: tuple, context: tuple, store=None) -> _RowMemo:
        """`store`: whose id is in `key` (kept alive while its memo is held)."""
        with self._mu:
            got = self._items.get(key)
            if got is None or got[0].context != context:
                got = self._items[key] = (_RowMemo(context), store)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
            return got[0]

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


# per-RFI results of the most recently built views (rows mostly shared with GROUP_CACHE's
# built groups; a big project's view is a few MB of rows)
ROW_MEMO_MAX = 6
ROW_MEMOS = RowMemoCache(ROW_MEMO_MAX)


class GenerationCache:
    """`Store.view_generation` per (cache store, project), reused for `ttl` seconds: a view
    request then costs no generation read. `forget(project)` (after this process's writes:
    a write route, a sync run) drops it, so this process reads its own writes at once;
    another process's write (the sync CLI) is seen within `ttl`. A read started before a
    `forget` (or `clear`) may predate that write: its value is returned but never cached
    (per-project epochs, moved by `forget`; `clear` moves every one)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._mu = threading.Lock()
        self._items: dict[tuple, tuple[str, float, Any]] = {}  # (gen, at, store kept alive)
        self._clock = clock
        self._epochs: dict[str, int] = {}  # project -> forgets so far (a few ints per project)
        self._cleared = 0

    def get(self, key_store, store, project_id: str, ttl: float) -> str:
        if ttl <= 0:
            return store.view_generation(project_id)
        key = (id(key_store), project_id)
        now = self._clock()
        with self._mu:
            got = self._items.get(key)
            if got is not None and now - got[1] < ttl:
                return got[0]
            epoch = (self._cleared, self._epochs.get(project_id, 0))
        gen = store.view_generation(project_id)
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
GENERATION_TTL_SECONDS = 1.0  # ProjectRegistry's services (tests build services without it)


def forget_generation(project_id: str) -> None:
    """This process wrote to the project's view inputs: its next view request reads the
    generation again (`GenerationCache.forget`)."""
    GENERATIONS.forget(project_id)


class _HealthCache:
    """`Store.view_health` per (cache store, project, view generation), the most recent
    `max_items` (it is a whole-project aggregate; it changes only with the generation)."""

    def __init__(self, max_items: int = 16):
        self.max_items = max_items
        self._mu = threading.Lock()
        self._items: OrderedDict[tuple, tuple[dict, Any]] = OrderedDict()

    def get(self, key: tuple, load: Callable[[], dict], store=None) -> dict:
        """`store`: whose id is in `key` (kept alive while its entry is held)."""
        with self._mu:
            got = self._items.get(key)
            if got is not None:
                self._items.move_to_end(key)
                return got[0]
        value = load()
        with self._mu:
            self._items[key] = (value, store)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
        return value

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


HEALTH_CACHE = _HealthCache()


@dataclass
class _Placed:
    """One listed RFI of a built group: its search text (lower case, for `q`), the inputs of
    the per-user `newState` (created, became candidate, first seen, ACC updated), its bucket
    and its row as built with `newState` None."""
    hay: str
    when: tuple
    bucket: str
    row: dict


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

    def claim(self, key: tuple) -> tuple[_Flight, bool]:
        """(flight, True) = the caller builds `key` and must `release` it; (flight, False) =
        another thread is building it (wait on `flight.done`, then `get`)."""
        with self._mu:
            fl = self._building.get(key)
            if fl is not None:
                return fl, False
            fl = self._building[key] = _Flight()
            return fl, True

    def take_fallback(self, key: tuple, flight: _Flight) -> bool:
        """True for the first waiter that gives up on `flight`'s build: it builds too (and
        must `release`); everyone else keeps waiting (no stampede of duplicate builds)."""
        with self._mu:
            if self._building.get(key) is not flight or flight.fallback:
                return False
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
                return None
            self._items.move_to_end(key)
            return got[1]

    def put(self, key: tuple, store, result: _GroupResult) -> None:
        with self._mu:
            self._items[key] = (store, result)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
            fl = self._building.get(key)
        if fl is not None:
            fl.done.set()  # waiters take the result now (a fallback may still be running)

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
    """Cyclic GC off while any group build runs (process-wide, nesting/thread safe), back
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

GROUP_CACHE_MAX = 12  # a closed group of a big project is a few MB of rows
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


class NotCacheable(Exception):
    """The group can't be cached (e.g. legacy highlights compared with rules): never
    pre-warmed or remembered for pre-warm."""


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
    highlight_shadow: bool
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
    return {"view": r.view_id, "group": r.group, "fields": fields,
            "admin": bool(getattr(r.user, "is_admin", False)),
            "upn": str(getattr(r.user, "upn", "") or ""),
            "savedQuery": bool(r.saved_query), "shadow": bool(r.highlight_shadow),
            "at": int(r.wall // 60) * 60, "landing": landing}


def _parse_record(rec) -> tuple | None:
    """(view, group, fields, user, saved_query, shadow, at, landing) of a stored record;
    None when it is not one (an older or damaged value is ignored, never raised)."""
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
    return (view, group, fields, user, bool(rec.get("savedQuery", True)),
            bool(rec.get("shadow", True)), at, bool(rec.get("landing")))


def _recent_key(project_id: str, view_id: str, group: str, fields, user, saved_query: bool,
                highlight_shadow: bool) -> tuple:
    fkey = tuple(fields) if isinstance(fields, list) else fields
    return (project_id, view_id, group, fkey, bool(getattr(user, "is_admin", False)),
            saved_query, highlight_shadow)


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
    small pool) when it has one. Uncacheable groups are never remembered. Failures are
    logged, never raised.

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
    Read and written through the pre-warm store; failures are logged, never raised."""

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

    def register(self, service) -> None:
        """The project's current ViewService: its entry point is pre-warmed on a kick even
        when nothing was requested yet (after a restart, a quiet night)."""
        with self._mu:
            self._services[service.project_id] = service

    def note(self, service, view_id: str, user, fields, group: str, *, saved_query: bool,
             highlight_shadow: bool) -> None:
        key = _recent_key(service.project_id, view_id, group, fields, user, saved_query,
                          highlight_shadow)
        with self._mu:
            new = key not in self._recent
            recent = _Recent(service, view_id, user, fields, group, saved_query,
                             highlight_shadow, self.monotonic(), self.wall())
            self._recent[key] = recent
            self._recent.move_to_end(key)
            if group == DEFAULT_GROUP:
                self._landing[service.project_id] = (key, recent)
            while len(self._recent) > self.max_keys:
                self._recent.popitem(last=False)
        if new:
            self._persist_soon(service.project_id, service)

    def forget(self, service, view_id: str, user, fields, group: str, *, saved_query: bool,
               highlight_shadow: bool) -> None:
        """Drop a group from the recents (it can't be cached: pre-warming it is wasted)."""
        key = _recent_key(service.project_id, view_id, group, fields, user, saved_query,
                          highlight_shadow)
        with self._mu:
            self._recent.pop(key, None)
            landing = self._landing.get(service.project_id)
            if landing is not None and landing[0] == key:
                del self._landing[service.project_id]

    def kick(self, project_id: str, *, write: bool = False) -> bool:
        """Pre-warm the project's entry point and recent groups in the background; False
        when it has neither (no registered service, nothing requested).
        `write`: kicked by a write route (debounced `write_debounce`, else `debounce`).
        Never blocks, never raises."""
        try:
            with self._mu:
                if (project_id not in self._services and project_id not in self._landing
                        and not any(k[0] == project_id for k in self._recent)):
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
        parsed = [p for _, p in sorted(
            ((i, p) for i, p in enumerate(map(_parse_record, records)) if p is not None),
            key=lambda ip: (ip[1][6], ip[0]), reverse=True)]
        restored = 0
        with self._mu:
            for view, group, fields, user, sq, sh, at, landing in parsed:
                age = max(0.0, now_w - at)
                key = _recent_key(pid, view, group, fields, user, sq, sh)
                r = _Recent(service, view, user, fields, group, sq, sh, now_m - age, at)
                if landing and pid not in self._landing:
                    self._landing[pid] = (key, r)
                if age <= self.max_age and key not in self._recent:
                    # older than anything remembered in this process: behind it
                    self._recent[key] = r
                    self._recent.move_to_end(key, last=False)
                    restored += 1
            while len(self._recent) > self.max_keys:
                self._recent.popitem(last=False)
        return restored

    def _snapshot(self, pid: str) -> dict:
        """The project's recents (oldest first) and landing group, as stored."""
        with self._mu:
            items = [r for k, r in self._recent.items() if k[0] == pid]
            landing = self._landing.get(pid)
        out = [_recent_record(r, False) for r in items]
        if landing is not None:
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
        return [(_recent_key(pid, view_id, group, fields, user, True, True),
                 _Recent(service, view_id, user, fields, group, True, True, self.monotonic()),
                 True)
                for view_id, fields, group in groups]

    def _todo(self, pid: str) -> list[tuple[tuple, _Recent, bool]]:
        """(key, group, entry point) to rebuild, in order: the first shared view's default
        group, the last requested default group, then the recents, most recent first; each
        key once, at most `max_keys`."""
        with self._mu:
            service = self._services.get(pid) or next(
                (r.service for k, r in reversed(self._recent.items()) if k[0] == pid), None)
        self._restore(pid, service)
        now = self.monotonic()
        with self._mu:
            for k in [k for k, r in self._recent.items()
                      if k[0] == pid and now - r.at > self.max_age]:
                del self._recent[k]
            service = self._services.get(pid)
            landing = self._landing.get(pid)
            recent = [(k, r, False) for k, r in reversed(self._recent.items()) if k[0] == pid]
        todo = self._entry(pid, service)
        if landing is not None:
            todo.append((landing[0], landing[1], True))
        seen: set[tuple] = set()
        out = []
        for item in todo + recent:
            if item[0] not in seen:
                seen.add(item[0])
                out.append(item)
        return out[:self.max_keys]

    def _pass(self, pid: str) -> None:
        todo = self._todo(pid)
        t0 = time.perf_counter()
        built = 0
        for k, r, entry in todo:
            with self._mu:
                if pid in self._kicked:
                    log.info("project %s: view pre-warm restarted by a newer write", pid)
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
                            return
                    built += bool(r.service.prewarm_group(
                        r.view_id, r.user, r.fields, r.group, saved_query=r.saved_query,
                        highlight_shadow=r.highlight_shadow, health=entry))
            except (NotFound, NotCacheable):
                with self._mu:
                    if self._recent.get(k) is r:
                        del self._recent[k]  # the view is gone (or no longer theirs / cacheable)
                    if self._landing.get(pid, (None, None))[1] is r:
                        del self._landing[pid]
            except Exception:  # noqa: BLE001 - one group never stops the others
                log.exception("project %s: pre-warm of view %s (%s) failed", pid, r.view_id,
                              r.group)
        if todo:
            log.info("project %s: view pre-warm built %d of %d groups in %.0f ms", pid, built,
                     len(todo), (time.perf_counter() - t0) * 1000.0)
            self._persist_soon(pid, todo[0][1].service)  # the one writer per project


@dataclass
class _ViewPlan:
    """One saved view compiled for a request. A part that can't be used is None (skipped with
    a warning, never a 500 or a blank view)."""
    view: dict
    base: CompiledBase | None
    filter: Compiled | None


def _default_sample() -> bool:
    return random.random() < SHADOW_RATE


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
                 catalog_source: str | None = None, conditions_mode: str | None = None,
                 shadow_sample: Callable[[], bool] | None = None,
                 highlight_source: str | None = None, highlight_shadow: bool = True,
                 prewarm: GroupPrewarmer | None = None, prewarm_store=None,
                 generation_ttl: float = 0.0):
        self.store = store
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
        # None = `FIELD_CATALOG_SOURCE`, read per request (switching needs no rebuild)
        self.catalog_source = catalog_source
        # None = the project's `conditions_mode`, read per request; else an in-process override
        self.conditions_mode = conditions_mode
        self.shadow_sample = shadow_sample or _default_sample
        # None = the project's `highlight_source`, read per request; else an in-process override
        self.highlight_source = highlight_source
        # False: the legacy source never compares with (or counts) the project's rules
        self.highlight_shadow = highlight_shadow
        # (data version, project catalog, catalog with value lists): the conditions catalog
        # needs every stored RFI, so it is rebuilt only when a sync ran or the catalog changed
        self._conditions_catalog: tuple | None = None
        # request contexts per kind: (key with the view generation, context) - `_cached_ctx`
        self._ctx_cache: dict[Any, tuple] = {}

    def effective_mode(self, project: dict | None = None) -> str:
        """`legacy` | `shadow` | `conditions`: the override, else the project's column.
        `project`: the row the request already read (None = read it)."""
        if project is None:
            project = self.store.get_project(self.project_id)
        return cproject.effective_mode(project or {}, self.conditions_mode)

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _resolve(view) -> tuple[str, int]:
        """Canonical view name and increment; NotFound for anything but INC 1-6 (the retired
        "Custom Search" view included)."""
        n = parse_view_increment(view)
        if n is None:
            raise NotFound()
        return f"INC {n}", n

    def _catalog(self, store=None) -> Catalog:
        """The project's field catalog; built once per request (`_context` / `rfi_detail`),
        never per RFI. `store`: read through it instead (`rfi_detail`'s read-once store)."""
        return load_catalog(store if store is not None else self.store, self.project_id,
                            source=self.catalog_source)

    @staticmethod
    def _detail_order(catalog: Catalog) -> list[str]:
        """Visible custom field keys in detail-panel order: the catalog's order, except that the
        legacy source keeps today's order (field-list fields in file order, then learned names
        by `norm_attr_name`), so UCSF is unchanged until the switch (removed in Task 17)."""
        keys = [f.key for f in catalog.fields if f.origin == "custom" and f.visible]
        if catalog.version == LEGACY_VERSION:
            rank = {k: i for i, k in enumerate(
                custom_field_order({"attributes": catalog.attribute_names()}))}
            keys.sort(key=lambda k: rank.get(k, len(rank)))
        return keys

    def _highlight_source(self, project: dict | None = None) -> str:
        """`legacy` | `rules`: the override, else the project's column (a project without a
        row, or an unknown value, keeps the legacy flags). `project`: the row the request
        already read (saves a round trip)."""
        source = self.highlight_source
        if source is None:
            if project is None:
                project = self.store.get_project(self.project_id)
            source = (project or {}).get("highlight_source")
        return source if source in highlights.SOURCES else highlights.DEFAULT_SOURCE

    def _highlights(self, catalog: Catalog, cctx: ConditionContext | None = None, *,
                    shadow: bool = True, project: dict | None = None
                    ) -> highlights.HighlightEval:
        """The request's highlights. Rules compile with `cctx` when the request already built
        one (conditions mode); otherwise with a context built only when there is an enabled
        rule: the bare catalog (no read of every RFI) unless a rule uses a value-list field,
        then the cached conditions context."""
        def factory(conds: list) -> ConditionContext:
            return cctx if cctx is not None else self.rules_context(conds, catalog)

        return highlights.for_view(self.store, self.project_id, catalog, factory,
                                   self._highlight_source(project),
                                   shadow=shadow and self.highlight_shadow)

    def rules_context(self, conds: list, catalog: Catalog | None = None) -> ConditionContext:
        """The condition context to compile, validate or describe `conds` (highlight rule
        conditions): the bare catalog (no read of every RFI) unless one of them uses a
        value-list field (Discipline / Category), then the cached conditions context."""
        catalog = catalog if catalog is not None else self._catalog()
        if cproject.needs_value_lists(conds):
            return self._conditions_context(catalog)
        return cproject.context(self.store, self.project_id, catalog=catalog,
                                now=self.now().astimezone(PT))

    def _context(self, project: dict | None = None) -> dict:
        ctx = self._base_context()
        ctx["highlights"] = self._highlights(ctx["catalog"], project=project)
        return ctx

    def _base_context(self) -> dict:
        identity = self.store.get_acc_identity(self.project_id)
        types = self.store.get_config(self.project_id, "rfi_types") or {}
        catalog = self._catalog()
        # cell text: every option's label ("Unnamed option N" when unnamed, never an id)
        option_map = catalog.option_display_labels()
        increment = increment_field(catalog)
        if increment.key is None:
            log.warning("project %s: %s", self.project_id, increment.warning())
        return {
            "identity": identity,
            "user_id": identity.get("user_id") if identity else None,
            "types": types,
            # The Increment field is found by name (`named_fields`); user decision: its options
            # stay field-list-only for a field the field list knows (UCSF), so a catalog name
            # can never move an RFI between INC buckets
            "options": increment.options,
            "increment_key": increment.key,
            "increment_warning": increment.warning(),
            "locations": self.store.get_locations(self.project_id),
            "option_map": option_map,
            "date_keys": catalog.date_keys(),
            "catalog": catalog,
        }

    @staticmethod
    def _wants(fields, key: str, star: bool = True) -> bool:
        if fields == "*":
            return star
        return fields is not None and key in fields

    def _derived(self, rfis: list[StoredRfi], fields) -> dict[str, dict] | None:
        """Per-RFI derived data (one query), only when a derived field is requested."""
        if not (self._wants(fields, RECEIVED_FIELD) or self._wants(fields, RESPONDED_FIELD)
                or self._wants(fields, INC3_LOG_FIELD, star=False)):
            return None
        ids = [r.data.get("id") for r in rfis if r.data.get("id")]
        return self.store.get_rfi_derived(self.project_id, ids) if ids else {}

    def _new_state(self, rfi: StoredRfi, last: datetime | None) -> str | None:
        """User rule 2026-11-25: flag ACC activity from the last 24 h. "new" = created in ACC, or
        assigned to NYA after our first import, within the window; "updated" = changed in ACC
        within the window. The user's "mark all seen" cutoff narrows the window."""
        return self._new_state_at(parse_ts(rfi.data.get("createdAt")), rfi.became_candidate_at,
                                  rfi.first_seen_at, rfi.acc_updated_at, last)

    def _new_state_at(self, created: datetime | None, joined: datetime | None,
                      first_seen: datetime, updated: datetime | None,
                      last: datetime | None) -> str | None:
        """`_new_state` from the RFI's created / became-candidate / first-seen / ACC-updated
        times."""
        cutoff = self.now() - NEW_WINDOW
        if last is not None and last > cutoff:
            cutoff = last
        if created is not None and created > cutoff:
            return "new"
        if joined is not None and joined > cutoff and joined > first_seen:
            return "new"
        if updated is not None and updated > cutoff:
            return "updated"
        return None

    def _bucket(self, rfi: StoredRfi, n: int, ctx: dict,
                decisions: dict[str, Decision]) -> tuple[str | None, dict]:
        """Decision-first bucketing. Returns (bucket or None = not shown, meta)."""
        data = rfi.data
        ev = collect_evidence(data, ctx["types"], ctx["options"], ctx["increment_key"])
        sig = evidence_signature(ev)
        meta = {"signature": sig, "decision": None, "decisionVersion": None,
                "decisionStale": False}
        cls = classify(ev, n)
        meta["matchedBy"] = cls.matched_by if cls else ""
        meta["reason"] = cls.reason if cls else ""
        d = decisions.get(data.get("id"))
        decided = self._decision_first(meta, d, d is not None and d.signature == sig,
                                       cls is not None)
        if decided is not None:
            return decided, meta
        if cls is None:
            return None, meta
        return ("items" if cls.tier == "high" else "review"), meta

    @staticmethod
    def _decision_first(meta: dict, d: Decision | ViewDecision | None, fresh: bool,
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

    def _row(self, rfi: StoredRfi, meta: dict, new_state: str | None, fields, ctx: dict,
             derived: dict[str, dict] | None = None) -> dict:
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
        row["flags"] = ctx["highlights"].row(rfi.data)
        if derived is not None:
            extra = derived.get(rfi.data.get("id")) or {}
            received = self._received(rfi.data, extra, ctx.get("received"))
            if self._wants(fields, RECEIVED_FIELD):
                row[RECEIVED_FIELD] = received.isoformat() if received else None
            if self._wants(fields, RESPONDED_FIELD):
                # blank without a receipt date ("at/after Received by NYA")
                responded = (inc3_log.first_response_at(rfi.data, received, ctx["user_id"])
                             if received is not None else None)
                row[RESPONDED_FIELD] = responded.isoformat() if responded else None
            if self._wants(fields, INC3_LOG_FIELD, star=False):
                row[INC3_LOG_FIELD] = inc3_log.log_row(
                    row, user_id=ctx["user_id"], received=received,
                    attachment_names=[f["name"] for f in display_files(extra) or []],
                    fields=self._log_fields(ctx))
        if fields is None:
            return pick_fields(row, None)
        if fields == "*":
            out = dict(row)
            for k in ROW_META:
                out.setdefault(k, None)
            return out
        return pick_fields(row, fields)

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
    def _received(data: dict, extra: dict, spec: tuple[dict, str] | None) -> datetime | None:
        """"Received by NYA": with `spec` (conditions mode: the definition and its hash) the v2
        value when it was derived with the current definition, else (or when that gives
        nothing) the legacy value -- the old value shows until re-derived, never a blank."""
        if spec is not None and extra.get("receivedDefHash") == spec[1]:
            got = received_value(data, extra.get("receivedAtV2"), spec[0])
            if got is not None:
                return got
        return received_fallback(data, extra.get("receivedAt"))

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
        """The by-name view route. `conditions` mode: the shared view whose id or name is
        `view` (an INC-named view drops `q`'s terms for its own increment, as today) with the
        group `group` (as `get_view_rows`); otherwise today's INC 1-6 view (`group` and
        `notices` ignored), compared (sampled) with the conditions result in `shadow` mode.
        Unknown group -> ValueError("invalid_group")."""
        t0 = time.perf_counter()
        group = _group_key(group)
        gen = self._generation()  # first: see get_view_rows
        project = self.store.get_project(self.project_id) or {}  # read once per request
        mode = cproject.effective_mode(project, self.conditions_mode)
        if mode == "conditions":
            saved = self._alias(view)
            terms = parse_query(q)
            n = parse_view_increment(saved["name"])
            if n is not None:
                terms = strip_increment_terms(terms, n)
            return self._view_rows(saved, user, terms, fields, t0=t0, project=project,
                                   group=group, notices=notices, gen=gen)
        name, n = self._resolve(view)
        result = self._legacy_view(name, n, user, q, fields, t0, project=project, gen=gen)
        if mode == "shadow" and self._sampled():
            self._shadow(name, n, result, user, q)
        return result

    def _legacy_view(self, name: str, n: int, user, q: str, fields, t0: float, *,
                     project: dict | None = None, gen: str | None = None) -> dict:
        fields = self._parse_fields(fields)
        ctx = self._cached_ctx(gen, "legacy", lambda: self._context(project))
        warnings = self._base_warnings(ctx)
        if ctx["increment_warning"]:
            warnings.append(ctx["increment_warning"])

        rfis = (self.store.open_candidates(self.project_id, ctx["user_id"])
                if ctx["user_id"] else [])
        decisions = self.store.get_decisions(self.project_id, n)
        terms = strip_increment_terms(parse_query(q), n)
        last = self.store.get_last_seen(self.project_id, user.oid, name)

        out: dict[str, list[dict]] = {b: [] for b in BUCKETS}
        new = updated = pending = 0
        shown: list[tuple[StoredRfi, str, dict, str | None]] = []
        for rfi in rfis:
            if not rfi.has_detail:
                pending += 1
            bucket, meta = self._bucket(rfi, n, ctx, decisions)
            if bucket is None or not matches_query(rfi.data, terms):
                continue
            state = self._new_state(rfi, last)
            new += state == "new"
            updated += state == "updated"
            shown.append((rfi, bucket, meta, state))
        derived = self._derived([s[0] for s in shown], fields)
        for rfi, bucket, meta, state in shown:
            out[bucket].append(self._row(rfi, meta, state, fields, ctx, derived))
        for rows in out.values():
            rows.sort(key=lambda r: str(r.get("customIdentifier") or ""), reverse=True)

        sync = self._sync_warnings(warnings, user, ctx, pending)
        duration_ms = (time.perf_counter() - t0) * 1000.0
        log.info("view %s (legacy): %d candidates, %.1f ms (full: %d evaluated)", name,
                 len(rfis), duration_ms, len(rfis))
        return {
            "view": name,
            "increment": n,
            "generatedAt": self.now().isoformat(),
            **out,
            "warnings": warnings,
            "sync": sync,
            "counts": {"items": len(out["items"]), "review": len(out["review"]),
                       "rejected": len(out["rejected"]), "new": new, "updated": updated},
            "flagDefs": ctx["highlights"].defs,
            "durationMs": duration_ms,  # for Server-Timing; not part of the view contract
        }

    @staticmethod
    def _base_warnings(ctx: dict) -> list[str]:
        warnings: list[str] = []
        identity = ctx["identity"]
        if not identity or not identity.get("connected"):
            warnings.append(WARN_DISCONNECTED)
        if not ctx["types"]:
            warnings.append(WARN_NO_TYPES)
        return warnings

    def _sync_warnings(self, warnings: list[str], user, ctx: dict, pending: int) -> dict:
        """Append the sync / pending / flag warnings; returns `sync_health`."""
        sync = self.store.sync_health(self.project_id)
        # Users are warned only when the changes-only sync is behind (that is what they see);
        # an overdue full sync stays visible to monitoring via sync.stale.
        inc_ok = parse_ts(sync.get("lastIncrementalSuccessAt"))
        if inc_ok is None or self.now() - inc_ok > timedelta(seconds=STALE_INCREMENTAL_SECONDS):
            warnings.append(WARN_STALE)
        if pending:
            warnings.append(f"details pending for {pending} RFIs")
        if getattr(user, "is_admin", False) and ctx["highlights"].legacy_inactive:
            # only an admin can fix this (import an ACC export), so only admins see it
            warnings.append(flag_rules.WARN_FLAGS_INACTIVE)
        if ctx["highlights"].unreadable:
            # anyone could mistake "no highlights" for "nothing matched": say it to everyone
            warnings.append(highlights.WARN_RULES_UNREADABLE)
        return sync

    # ------------------------------------------------------------------ saved views

    def _conditions_context(self, catalog: Catalog | None = None) -> ConditionContext:
        """The project's condition context. Its catalog (Discipline / Category as lists of the
        stored values) reads every stored RFI, so it is cached per data version: rebuilt only
        when RFI rows were actually written (`get_rfi_data_version`; a refresh sync that changed
        nothing keeps it warm) or the project catalog changed."""
        catalog = catalog if catalog is not None else self._catalog()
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
        return LIVE_ROWS.get(self._cache_store, self.project_id, version,
                             lambda: self._snapshot(("data", version)).live_data())

    def _snapshot(self, token) -> _Snapshot:
        """The project's live rows, current for `token` (`ROW_SNAPSHOTS`), read through this
        service's store, kept under its cache store."""
        return ROW_SNAPSHOTS.get(self.store, self._cache_store, self.project_id, token)

    def _generation(self) -> str:
        """`Store.view_generation`, reused for `generation_ttl` seconds (`GENERATIONS`)."""
        return GENERATIONS.get(self._cache_store, self.store, self.project_id,
                               self.generation_ttl)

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
        return defn, cproject.received_hash(defn, cctx.tag_sets, cctx.catalog.version,
                                            cctx.connection_user_id)

    def _conditions_ctx(self, *, highlight_shadow: bool = True, project: dict | None = None
                        ) -> tuple[dict, ConditionContext]:
        """The request context (as `_context`, with the v2 received definition) and the
        condition context, sharing one catalog read."""
        ctx = self._base_context()
        cctx = self._conditions_context(ctx["catalog"])
        ctx["highlights"] = self._highlights(ctx["catalog"], cctx, shadow=highlight_shadow,
                                             project=project)
        ctx["received"] = self._received_spec(cctx)
        return ctx, cctx

    def _own_view(self, view_id, user) -> dict:
        """A saved RFI view the user may see (shared, or their own private one); NotFound
        otherwise (others' private views are indistinguishable from unknown ones)."""
        view = (self.store.get_view_def(self.project_id, view_id)
                if isinstance(view_id, str) and view_id else None)
        if view is None or view.get("item_kind", "rfi") != "rfi":
            raise NotFound()
        if view.get("visibility") != "shared" and view.get("owner_key") != _owner_key(user):
            raise NotFound()
        return view

    def _alias(self, view) -> dict:
        """The old by-name routes: the shared view whose id is `view`, else whose name folds to
        it, else (for "INC3" spellings) the shared view named INC n; NotFound otherwise."""
        if not isinstance(view, str) or not view.strip():
            raise NotFound()
        shared = self.store.list_views(self.project_id, "rfi", None)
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
            got = compile_base(view["base_filter"], cctx)
            if isinstance(got, CompileError):
                log.warning("view %s: review rules not applied: %s", view.get("id"),
                            "; ".join(got.messages))
                warnings.append(WARN_BASE_SKIPPED)
            else:
                base = got
        flt = compile_condition(view.get("filter"), cctx)
        if isinstance(flt, CompileError):
            log.warning("view %s: filter not applied: %s", view.get("id"),
                        "; ".join(flt.messages))
            warnings.append(WARN_FILTER_SKIPPED)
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
        that same list."""
        want = VIEW_GROUPS.get(group)  # None = all three groups
        scope = cproject.scope_predicate(self.store, self.project_id, cctx)
        scope_ok = (not isinstance(scope, CompileError)
                    and scope[1] == project.get("scope_hash"))
        inv = cproject.involvement_predicate(self.store, self.project_id, cctx)
        inv_ok = not isinstance(inv, CompileError) and inv[1] == project.get("involvement_hash")
        if scope_ok and inv_ok:
            if gen is not None:
                snap = self._snapshot(("gen", split_generation(gen)[0]))
                return snap.view_rows(want), [], snap.group_counts(), snap.versions
            return (self.store.view_rows(self.project_id, want), [],
                    self.store.view_group_counts(self.project_id), None)
        rows, warnings = self._scope(cctx, user, scope)
        rows = [r for r in rows if not r.ignored]  # void / private: in no group (as view_rows)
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
        if group == DEFAULT_GROUP and not notices:
            return out
        if gen is None:
            health = self.store.view_health(self.project_id)
        else:  # a whole-project aggregate: once per generation (`HEALTH_CACHE`)
            health = HEALTH_CACHE.get(
                (id(self._cache_store), self.project_id, gen),
                lambda: self.store.view_health(self.project_id), self._cache_store)
        unread = int(health.get("history_unread") or 0)
        if group != DEFAULT_GROUP and unread > 0:
            out["coverage"] = {"historyUnread": unread}
        if notices:
            out["notices"] = {"goneFromAcc": int(health.get("gone_from_acc") or 0),
                              "detailWaiting": int(health.get("detail_waiting") or 0),
                              "ungrouped": int(health.get("ungrouped") or 0)}
        return out

    def _place(self, rfi: StoredRfi, plan: _ViewPlan,
               decisions: dict[str, ViewDecision]) -> tuple[str | None, dict]:
        """Base-filter bucketing, decision-first (a view without a usable base filter lists every
        RFI under `items`). Returns (bucket or None = not shown, meta)."""
        data = rfi.data
        meta = {"signature": None, "decision": None, "decisionVersion": None,
                "decisionStale": False, "matchedBy": "", "reason": ""}
        base = plan.base
        if base is None:
            if plan.filter is not None:
                meta.update(plan.filter.explain(data))
            return "items", meta
        sig = base.signature(data)
        meta["signature"] = sig
        where = base.bucket(data)
        if where is not None:
            meta.update((base.include if where == "include" else base.review).explain(data))
        d = decisions.get(data.get("id"))
        fresh = d is not None and d.signature is not None and d.signature == sig
        decided = self._decision_first(meta, d, fresh, where is not None)
        if decided is not None:
            return decided, meta
        if where is None:
            return None, meta
        return ("items" if where == "include" else "review"), meta

    def get_view_rows(self, view_id, user, q: str = "", fields=None,
                      group: str | None = DEFAULT_GROUP, notices: bool = False) -> dict:
        """A saved view's rows (any mode): today's view payload plus `viewId`, `hasReview` and
        `increment` (N for a view named "INC N", else None). `q` is applied as typed. Others'
        private views and unknown ids -> NotFound; unknown group -> ValueError("invalid_group").
        `conditions` mode: only the rows of `group` (GROUP_KEYS, default "With NYA now"),
        plus `group`, `groupCounts`, `coverage` and (when `notices`) `notices`
        (`_group_payload`); other modes ignore `group` and `notices`."""
        t0 = time.perf_counter()
        group = _group_key(group)
        # read first: whatever is read after it is at least as new, so a result cached under
        # it is never older than the generation it is filed under
        gen = self._generation()
        project = self.store.get_project(self.project_id) or {}  # read once per request
        view = self._own_view(view_id, user)
        grouped = cproject.effective_mode(project, self.conditions_mode) == "conditions"
        return self._view_rows(view, user, parse_query(q), fields, t0=t0, project=project,
                               group=group if grouped else None, notices=notices, gen=gen)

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
        if group is None:
            rfis, scope_warnings = self._scope(cctx, user)
        else:
            if project is None:
                project = self.store.get_project(self.project_id) or {}
            rfis, scope_warnings, counts_by_group, versions = self._group_rows(
                cctx, user, group, project, gen)
        if versions is None or terms:
            memo = None  # rows without versions (stale scope fallback): evaluated afresh
        warnings += scope_warnings
        decisions = (self.store.get_view_decisions(self.project_id, view["id"])
                     if plan.base is not None else {})
        saved = parse_query(view.get("query")) if saved_query else []

        pending = 0
        results: list = []  # per row: _Placed, None (not listed) or _MISS (evaluate)
        keys: dict[int, tuple] = {}  # position -> (rfi id, row key) to remember
        todo: list[int] = []
        for i, rfi in enumerate(rfis):
            if not rfi.has_detail:
                pending += 1
            rid = rfi.data.get("id")
            got = _MISS
            if memo is not None and rid and versions.get(rid) is not None:
                d = decisions.get(rid)
                rkey = (versions[rid],
                        None if d is None else (d.decision, d.version, d.signature))
                got = memo.get(rid, rkey)
                if got is _MISS:
                    keys[i] = (rid, rkey)
            results.append(got)
            if got is _MISS:
                todo.append(i)
        shown: list[tuple[int, str, dict]] = []
        for i in todo:
            rfi = rfis[i]
            results[i] = None
            if plan.filter is not None and not plan.filter.matches(rfi.data):
                continue
            bucket, meta = self._place(rfi, plan, decisions)
            if (bucket is None or not matches_query(rfi.data, saved)
                    or not matches_query(rfi.data, terms)):
                continue
            shown.append((i, bucket, meta))
        derived = self._derived([rfis[i] for i, _, _ in shown], fields)
        for i, bucket, meta in shown:
            rfi = rfis[i]
            results[i] = _Placed(search_text(rfi.data).lower(),
                                 (parse_ts(rfi.data.get("createdAt")), rfi.became_candidate_at,
                                  rfi.first_seen_at, rfi.acc_updated_at),
                                 bucket, self._row(rfi, meta, None, fields, ctx, derived))
        if memo is not None:
            memo.put_many(((rid, rkey, results[i]) for i, (rid, rkey) in keys.items()),
                          versions)
        placed = [p for p in results if p is not None]
        # one stable sort of every bucket at once: a bucket's rows keep the order a sort of
        # that bucket alone gives (and so does any subset of them, e.g. after `q`)
        placed.sort(key=lambda p: str(p.row.get("customIdentifier") or ""), reverse=True)
        return _GroupResult(placed, pending, warnings, counts_by_group, len(rfis), ctx,
                            evaluated=len(todo), reused=len(rfis) - len(todo))

    def _ctx_key(self, gen: str, kind) -> tuple:
        """What a cached request context depends on besides the store (`gen`): the catalog
        source (`FIELD_CATALOG_SOURCE` when not overridden) and the Pacific date ("today" of
        date conditions)."""
        return (gen, kind, self.catalog_source or default_source(),
                self.now().astimezone(PT).date())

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

    def _row_memo(self, view: dict, fields, saved_query: bool, highlight_shadow: bool,
                  gen: str, ctx: dict, cctx: ConditionContext) -> _RowMemo:
        """The view's per-RFI results (`ROW_MEMOS`). Its key holds everything of the build
        that is not per RFI and not in the store (view, fields, saved query, overrides); its
        context everything a result depends on besides the RFI's own row, derived row and
        decision: the view generation's context part (views, settings, rules, catalog,
        people, config, project row, ACC identity: any write to them starts the memo over),
        the Pacific date the results are computed with (`cctx.now_pt`'s, the date of the
        cached context: never the clock's now, which may be past midnight already), the
        catalog source, and both catalogs of the request (the conditions one holds
        Discipline / Category values read from every RFI)."""
        key = (id(self._cache_store), self.project_id, view["id"],
               fields if not isinstance(fields, list) else tuple(fields), saved_query,
               highlight_shadow, self.conditions_mode, self.highlight_source,
               self.highlight_shadow)
        context = (split_generation(gen)[1], self.catalog_source or default_source(),
                   cctx.now_pt.astimezone(PT).date(), ctx["catalog"], cctx.catalog)
        return ROW_MEMOS.get(key, context, self._cache_store)

    def _group_result(self, view: dict, user, terms: list[str], fields, *, saved_query: bool,
                      highlight_shadow: bool, project: dict | None, group: str | None,
                      gen: str | None, foreground: bool = True
                      ) -> tuple[_GroupResult | None, bool, bool]:
        """(the built group (`fields` parsed), built here (False: cached or, for a pre-warm,
        skipped), cacheable). Cached in `GROUP_CACHE` under `gen` for a group without `terms`
        (pure highlights); one build per key at a time: a request finding the same key being
        built (by a pre-warm or another request) waits for it up to
        `GROUP_BUILD_WAIT_SECONDS`, then at most one waiter builds it too
        (`GroupResultCache.take_fallback`). `foreground` False (a pre-warm): never waits, and
        skips (None) a key someone else builds or that can't be cached; it is not counted in
        `FOREGROUND_BUILDS`."""
        key = None
        if gen is not None and group is not None:
            key = (id(self._cache_store), self.project_id, view["id"], group,
                   fields if not isinstance(fields, list) else tuple(fields), saved_query,
                   highlight_shadow, bool(getattr(user, "is_admin", False)),
                   self._ctx_key(gen, "group"), self.conditions_mode,
                   self.highlight_source, self.highlight_shadow)
        built = GROUP_CACHE.get(key) if key is not None else None
        if built is not None:
            return built, False, True
        if not foreground and key is not None and GROUP_CACHE.building(key):
            return None, False, True  # someone builds it: nothing to pre-warm
        ctx, cctx = self._cached_ctx(gen, ("conditions", highlight_shadow), lambda: (
            self._conditions_ctx(highlight_shadow=highlight_shadow, project=project)))
        cache = key is not None and not terms and ctx["highlights"].pure
        # a cacheable build reuses the per-RFI results of the view's earlier builds
        memo = self._row_memo(view, fields, saved_query, highlight_shadow, gen, ctx,
                              cctx) if cache else None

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
            sib = ViewService(self.prewarm_store, self.project_id, now=self.now,
                              catalog_source=self.catalog_source,
                              conditions_mode=self.conditions_mode,
                              shadow_sample=self.shadow_sample,
                              highlight_source=self.highlight_source,
                              highlight_shadow=self.highlight_shadow)
            sib._cache_store = self._cache_store
            sib._catalog_owner = self
            self._prewarm_view = sib
        return self._prewarm_view

    def entry_groups(self) -> list[tuple[str, list[str] | None, str]]:
        """The project's entry point as (view id, fields, group): the default group of the
        view the UI opens when none is remembered (its first shared view, as `list_views`
        orders them), with the fields the UI asks it with (the view's enabled columns, None
        when it has none). [] unless the project is in `conditions` mode (legacy views are
        never cached) and has a shared view. Read through `prewarm_store`."""
        svc = self._prewarm_service()
        project = svc.store.get_project(self.project_id) or {}
        if cproject.effective_mode(project, self.conditions_mode) != "conditions":
            return []
        shared = svc.store.list_views(self.project_id, "rfi", None)
        if not shared:
            return []
        first = shared[0]
        return [(first["id"], column_keys(first.get("columns")) or None, DEFAULT_GROUP)]

    def prewarm_group(self, view_id: str, user, fields, group: str, *,
                      saved_query: bool = True, highlight_shadow: bool = True,
                      health: bool = False) -> bool:
        """Build (and cache) a saved view's group as `get_view_rows` does, without any
        per-user state, at the current view generation, through `prewarm_store`; True if
        built, False if already cached, being built elsewhere or the project is not in
        `conditions` mode. `health` (an entry-point group): also the project's coverage
        counts managers' requests add (`HEALTH_CACHE`). NotFound: the view is gone;
        NotCacheable: the group can't be cached (nothing to pre-warm)."""
        svc = self._prewarm_service()
        gen = svc.store.view_generation(self.project_id)  # first: see get_view_rows
        project = svc.store.get_project(self.project_id) or {}
        if cproject.effective_mode(project, self.conditions_mode) != "conditions":
            return False
        view = svc._own_view(view_id, user)
        _, built, cacheable = svc._group_result(
            view, user, [], svc._parse_fields(fields), saved_query=saved_query,
            highlight_shadow=highlight_shadow, project=project, group=group, gen=gen,
            foreground=False)
        if not cacheable:
            raise NotCacheable()
        if health:
            HEALTH_CACHE.get((id(self._cache_store), self.project_id, gen),
                             lambda: svc.store.view_health(self.project_id), self._cache_store)
        return built

    def _view_rows(self, view: dict, user, terms: list[str], fields, *,
                   saved_query: bool = True, t0: float | None = None,
                   highlight_shadow: bool = True, project: dict | None = None,
                   group: str | None = None, notices: bool = False,
                   gen: str | None = None) -> dict:
        """`group` None: every scope row (the shadow comparison, non-conditions modes).
        `gen` (`Store.view_generation`, read before anything else of the request): the
        request context and, for a group, the built group (`GROUP_CACHE`) are reused while it
        is unchanged; None = built from the store."""
        t0 = time.perf_counter() if t0 is None else t0
        fields = self._parse_fields(fields)
        built, fresh, cacheable = self._group_result(
            view, user, terms, fields, saved_query=saved_query,
            highlight_shadow=highlight_shadow, project=project, group=group, gen=gen)
        if self.prewarm is not None and gen is not None and group is not None and not terms:
            remember = self.prewarm.note if cacheable else self.prewarm.forget
            remember(self, view["id"], user, fields, group, saved_query=saved_query,
                     highlight_shadow=highlight_shadow)
        ctx = built.ctx
        warnings = list(built.warnings)
        last = self.store.get_last_seen(self.project_id, user.oid, view["id"])

        out: dict[str, list[dict]] = {b: [] for b in BUCKETS}
        new = updated = 0
        lowered = [t.lower() for t in terms]
        for p in built.placed:
            if lowered and not any(t in p.hay for t in lowered):
                continue
            state = self._new_state_at(*p.when, last)
            new += state == "new"
            updated += state == "updated"
            out[p.bucket].append({**p.row, "newState": state})

        sync = self._sync_warnings(warnings, user, ctx, built.pending)
        base = view.get("base_filter")
        duration_ms = (time.perf_counter() - t0) * 1000.0
        # group cache: hit (cached), incremental (built reusing per-RFI results) or full
        how = ("hit" if not fresh else "incremental" if built.reused else "full")
        log.info("view %s group %s: %d in scope, %.1f ms (%s: %d evaluated, %d reused)",
                 view["id"], group or "-", built.in_scope, duration_ms, how,
                 built.evaluated if fresh else 0, built.reused if fresh else built.in_scope)
        counts_by_group = built.counts_by_group
        extra = ({} if counts_by_group is None
                 else self._group_payload(group, counts_by_group, notices, gen))
        return {
            "view": view["name"],
            "viewId": view["id"],
            "increment": parse_view_increment(view["name"]),
            "hasReview": isinstance(base, dict) and base.get("review") is not None,
            "generatedAt": self.now().isoformat(),
            **out,
            "warnings": warnings,
            "sync": sync,
            "counts": {"items": len(out["items"]), "review": len(out["review"]),
                       "rejected": len(out["rejected"]), "new": new, "updated": updated},
            "flagDefs": ctx["highlights"].defs,
            **extra,
            "durationMs": duration_ms,  # for Server-Timing; not part of the view contract
        }

    # ------------------------------------------------------------------ shadow comparison

    def _sampled(self) -> bool:
        try:
            return bool(self.shadow_sample())
        except Exception:  # noqa: BLE001 - the shadow never affects the legacy answer
            log.warning("conditions shadow: sampling failed", exc_info=True)
            return False

    def _shadow(self, name: str, n: int, result: dict, user, q: str) -> None:
        """Compare the legacy `result` with the same-named shared view's conditions result
        (bucket membership and per-row decision freshness, same `q` terms; the saved query is
        not applied because the legacy result has none) and count it; never raises. No
        same-named view (not migrated) -> nothing recorded."""
        try:
            view = next((v for v in self.store.list_views(self.project_id, "rfi", None)
                         if fold_name(v["name"]) == fold_name(name)), None)
            if view is None:
                return
            # the legacy build already counted this request's highlight shadow
            other = self._view_rows(view, user, strip_increment_terms(parse_query(q), n), None,
                                    saved_query=False, highlight_shadow=False)
            lines = self._differences(result, other, view["id"])
            last = None
            if lines:
                last = {"view": name, "at": self.now().isoformat(),
                        "lines": lines[:SHADOW_MAX_LINES]}
                log.warning("conditions shadow: %s differs in %d RFIs: %s", name, len(lines),
                            "; ".join(lines[:5]))
            self.store.record_shadow(self.project_id, 1, 1 if lines else 0, last)
        except Exception:  # noqa: BLE001 - the shadow never affects the legacy answer
            log.warning("conditions shadow comparison for %s failed", name, exc_info=True)

    def _differences(self, legacy: dict, cond: dict, view_id: str) -> list[str]:
        """One line per RFI (named by number, never by id) whose bucket or decision freshness
        differs. "Stale stays stale" is intended, not a difference: a decision already stale
        at migration (v2 signature None) that the RFI was later edited back to is fresh in
        legacy but stays stale (to review) in the view."""
        def index(res):
            return {r["id"]: (b, r) for b in BUCKETS for r in res[b]}

        a, b = index(legacy), index(cond)
        decisions: dict[str, ViewDecision] | None = None
        lines: list[tuple[str, str]] = []
        for rid in set(a) | set(b):
            bucket_a, row_a = a.get(rid, (None, None))
            bucket_b, row_b = b.get(rid, (None, None))
            stale_a = bool(row_a and row_a.get("decisionStale"))
            stale_b = bool(row_b and row_b.get("decisionStale"))
            if bucket_a == bucket_b and stale_a == stale_b:
                continue
            if (row_a and row_b and bucket_a in ("items", "rejected") and bucket_b == "review"
                    and not stale_a and stale_b and row_a.get("decision") == row_b.get("decision")):
                if decisions is None:
                    decisions = self.store.get_view_decisions(self.project_id, view_id)
                d = decisions.get(rid)
                if d is not None and d.signature is None:
                    continue
            number = str((row_a or row_b).get("customIdentifier") or "").strip()
            label = f"RFI {number}" if number else "An RFI without a number"
            if bucket_a != bucket_b:
                text = (f"{label}: {_BUCKET_WORDS[bucket_a]} in legacy, "
                        f"{_BUCKET_WORDS[bucket_b]} with conditions")
            else:
                text = (f"{label}: decision {'stale' if stale_a else 'current'} in legacy, "
                        f"{'stale' if stale_b else 'current'} with conditions")
            lines.append((number, text))
        lines.sort(key=lambda t: t[0], reverse=True)
        return [text for _, text in lines]

    def _current(self, name: str, n: int, rfi_id: str, user, ctx: dict
                 ) -> tuple[dict | None, str | None]:
        """The current full row (all fields) and bucket for one RFI, or (None, None) if hidden."""
        rfi = self.store.get_rfi(self.project_id, rfi_id)
        if rfi is None or not is_candidate(extract_columns(rfi.data), rfi.deleted_at is not None,
                                           ctx["user_id"]):
            return None, None
        decisions = self.store.get_decisions(self.project_id, n)
        bucket, meta = self._bucket(rfi, n, ctx, decisions)
        if bucket is None:
            return None, None
        last = self.store.get_last_seen(self.project_id, user.oid, name)
        derived = self._derived([rfi], "*")
        return self._row(rfi, meta, self._new_state(rfi, last), "*", ctx, derived), bucket

    # ------------------------------------------------------------------ one RFI (detail panel)

    @staticmethod
    def _custom_field(field, label: str, value) -> dict:
        out = {"label": label, "value": value}
        if field.unnamed:
            out["unnamed"] = True  # the panel marks it: an admin can name it in setup
        if field.type == "date":
            out["type"] = "date"  # "YYYY-MM-DD"; the panel shows the app's date format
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
        cctx = (self._conditions_context(catalog)
                if self.effective_mode(project) == "conditions" else None)
        spec = self._received_spec(cctx) if cctx is not None else None
        received = self._received(data, extra, spec)
        files = display_files(extra)
        history = self.store.get_rfi_history(self.project_id, rfi_id)
        # the condition context read the people already (`store.get_people`)
        people = (cctx.people_names if cctx is not None
                  else self.store.get_people(self.project_id))
        _name_mentions(flat, people)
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
        """The by-name decision route. `conditions` mode aliases to the view (`decide_view`);
        otherwise today's decision, mirrored into the `inc-N` view's decisions (with its v2
        signature) when the project has that view with a base filter. `project`: the row the
        request already read (None = read it)."""
        if self.effective_mode(project) == "conditions":
            return self._decide_view(self._alias(view), rfi_id, decision, expected_version,
                                     signature, user)
        name, n = self._resolve(view)
        ctx = self._context()

        def evaluate(rfi: StoredRfi | None) -> tuple[str | None, bool]:
            if rfi is None:
                return None, decision is None
            ev = collect_evidence(rfi.data, ctx["types"], ctx["options"],
                                  ctx["increment_key"])
            candidate = is_candidate(extract_columns(rfi.data), rfi.deleted_at is not None,
                                     ctx["user_id"])
            eligible = (candidate and classify(ev, n) is not None) or decision is None
            return evidence_signature(ev), eligible

        mirror = self._legacy_mirror(n, ctx)
        extra = {"mirror": mirror} if mirror is not None else {}
        try:
            self.store.decide_atomic(self.project_id, n, rfi_id, decision, expected_version,
                                     signature, evaluate, f"{user.oid}|{user.upn}", **extra)
        except Conflict:
            row, bucket = self._current(name, n, rfi_id, user, ctx)
            raise Conflict(row, bucket) from None
        row, bucket = self._current(name, n, rfi_id, user, ctx)
        return {"row": row, "bucket": bucket}

    def _legacy_mirror(self, n: int, ctx: dict
                       ) -> Callable[[StoredRfi | None], tuple[str, str] | None] | None:
        """`row -> ("inc-N", v2 signature)` when the project has view `inc-N` with a usable base
        filter, else None (nothing mirrored; a legacy decision never fails because of it)."""
        view_id = f"inc-{n}"
        try:
            view = self.store.get_view_def(self.project_id, view_id)
            if not view or not isinstance(view.get("base_filter"), dict):
                return None
            base = compile_base(view["base_filter"], self._conditions_context(ctx["catalog"]))
        except Exception:  # noqa: BLE001 - the legacy decision stands on its own
            log.warning("view %s: decision not mirrored", view_id, exc_info=True)
            return None
        if isinstance(base, CompileError):
            log.warning("view %s: decision not mirrored: %s", view_id, "; ".join(base.messages))
            return None
        return lambda rfi: None if rfi is None else (view_id, base.signature(rfi.data))

    def decide_view(self, view_id, rfi_id: str, decision: str | None,
                    expected_version: int | None, signature: str, user, *,
                    project: dict | None = None, view: dict | None = None) -> dict:
        """Accept / Reject (None = clear) on a saved view with a review pile, `conditions` mode
        only (else ValueError("conditions_not_enabled")); `inc-N` views also write the legacy
        decision (both signatures until phase F). Conflict(current row, bucket) as `decide`.
        `view`: the definition the route already read and checked (`stored_view`)."""
        if self.effective_mode(project) != "conditions":
            raise ValueError("conditions_not_enabled")
        if view is None:
            view = self._own_view(view_id, user)
        return self._decide_view(view, rfi_id, decision, expected_version, signature, user)

    def _decide_view(self, view: dict, rfi_id: str, decision: str | None,
                     expected_version: int | None, signature: str, user) -> dict:
        base_def = view.get("base_filter")
        if not isinstance(base_def, dict) or base_def.get("review") is None:
            raise ValueError("no_review_pile")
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

        m = _INC_VIEW_ID.match(view["id"])
        mirror = None
        if m is not None:
            n = int(m.group(1))

            def mirror(rfi: StoredRfi | None) -> tuple[int, str] | None:
                if rfi is None:
                    return None
                ev = collect_evidence(rfi.data, ctx["types"], ctx["options"],
                                  ctx["increment_key"])
                return n, evidence_signature(ev)

        try:
            self.store.decide_view_atomic(self.project_id, view["id"], rfi_id, decision,
                                          expected_version, signature, evaluate,
                                          f"{user.oid}|{user.upn}", mirror=mirror)
        except Conflict:
            row, bucket = self._current_view(plan, rfi_id, user, ctx, in_scope)
            raise Conflict(row, bucket) from None
        row, bucket = self._current_view(plan, rfi_id, user, ctx, in_scope)
        return {"row": row, "bucket": bucket}

    def _current_view(self, plan: _ViewPlan, rfi_id: str, user, ctx: dict,
                      in_scope: Callable[[dict], bool]) -> tuple[dict | None, str | None]:
        """The current full row and bucket of one RFI in a saved view, or (None, None) (also
        for an RFI NYA never took part in: not listed in any group)."""
        rfi = self.store.get_rfi(self.project_id, rfi_id)
        if (rfi is None or rfi.deleted_at is not None or rfi.nya_first_seen_at is None
                or not in_scope(rfi.data)):
            return None, None
        if plan.filter is not None and not plan.filter.matches(rfi.data):
            return None, None
        view_id = plan.view["id"]
        decisions = self.store.get_view_decisions(self.project_id, view_id)
        bucket, meta = self._place(rfi, plan, decisions)
        if bucket is None:
            return None, None
        last = self.store.get_last_seen(self.project_id, user.oid, view_id)
        derived = self._derived([rfi], "*")
        return self._row(rfi, meta, self._new_state(rfi, last), "*", ctx, derived), bucket

    def mark_seen(self, view, user, cutoff: Any, *, project: dict | None = None) -> dict:
        """By name; in `conditions` mode visits are keyed by the aliased view's id. Returns
        `_set_seen`'s answer (what Undo needs)."""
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
        """The visit key of a view: a saved view's id; by name, the aliased view's id in
        `conditions` mode, else the name. Mark and undo both use it, so they never differ."""
        if saved is not None:
            return saved["id"]
        if self.effective_mode(project) == "conditions":
            return self._alias(view)["id"]
        name, _ = self._resolve(view)
        return name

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
