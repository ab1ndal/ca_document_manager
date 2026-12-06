"""Glue between the pure condition engine and one project's stored settings: the condition
context, the scope as a condition, the scope / received-definition hashes, the materialised
`rfis.in_scope` (re-scoped under the sync lock) and the read-only stale fallback for views.

Everything project-specific is read from the store (`projects.scope`, `projects.scope_hash`,
`projects.conditions_mode`, the `tag_sets:rfi` / `received:rfi` settings documents, views);
nothing about a particular project lives in code.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
from datetime import datetime

from backend.acc.fields import VALUE_LIST_KEYS
from backend.catalog import load_catalog
from backend.conditions.engine import compile
from backend.conditions.fields import PT, RECEIVED_KEY, with_value_lists
from backend.conditions.history import DEFAULT_RECEIVED, compile_received, received_at
from backend.conditions.model import (CONDITION_VERSION, CompileError, ConditionContext,
                                      referenced_fields, referenced_tag_sets)
from backend.conditions.tags import TagSet
from backend.store import NYA_SCOPE, OPEN_STATUSES, ScopeFn, StoredRfi

__all__ = ["NYA_SCOPE", "apply_rules", "context", "effective_mode", "ensure_involvement",
           "ensure_scope", "involvement_current", "involvement_predicate", "live_scope_rows",
           "load_tag_sets", "needs_value_lists", "received_definition", "received_hash",
           "rederive_received", "scope_condition", "scope_hash", "scope_predicate",
           "stored_marked_scope_rows", "tag_sets_in_use"]

logger = logging.getLogger(__name__)

KIND = "rfi"
LEGACY_SCOPE_KIND = "assigned_to_connection"
HASH_VERSION = 1

SCOPE_NOT_TIMED = "The scope can't depend on today's date (dates or days open)"
SCOPE_NO_RECEIVED = "The scope can't use Received by NYA"
REDERIVE_BATCH = 2000



# ---------------------------------------------------------------- settings as conditions

def _legacy_scope(statuses) -> dict:
    return {"v": CONDITION_VERSION, "kind": KIND, "root": {"all": [
        {"field": "status", "op": "in", "values": list(statuses)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]}}


def scope_condition(project: dict) -> dict:
    """The project's scope as a condition: `projects.scope = {"rfi": cond}` -> cond; the legacy
    `{"kind": "assigned_to_connection", "statuses": [...]}` -> `status in statuses AND assignedTo
    in [connection]`; anything else -> that rule with the open statuses (today's default)."""
    scope = (project or {}).get("scope")
    if isinstance(scope, dict):
        if isinstance(scope.get(KIND), dict):
            return copy.deepcopy(scope[KIND])
        statuses = scope.get("statuses")
        if scope.get("kind") == LEGACY_SCOPE_KIND and isinstance(statuses, list):
            return _legacy_scope(statuses)
    return _legacy_scope(OPEN_STATUSES)


def load_tag_sets(store, project_id: str) -> dict[str, TagSet]:
    """id -> TagSet from the `tag_sets:rfi` document (absent -> none). An entry that can't be
    read is skipped with a warning (leaves naming it then fail to compile, never crash)."""
    value = store.get_settings_doc(project_id, "tag_sets:rfi")["value"] or []
    out: dict[str, TagSet] = {}
    for raw in value if isinstance(value, list) else []:
        try:
            ts = TagSet.from_json(raw)
        except ValueError as e:
            logger.warning("project %s: a stored tag set was skipped: %s", project_id, e)
            continue
        out[ts.id] = ts
    return out


def received_definition(store, project_id: str) -> dict:
    """The `received:rfi` document, or the default definition when none is stored."""
    value = store.get_settings_doc(project_id, "received:rfi")["value"]
    return copy.deepcopy(value if value is not None else DEFAULT_RECEIVED)


def _received_condition(defn) -> dict | None:
    """The definition's condition as a full condition (it may be stored as a bare root)."""
    cond = defn.get("condition") if isinstance(defn, dict) else None
    if not isinstance(cond, dict):
        return None
    if "root" in cond:
        return cond
    return {"v": CONDITION_VERSION, "kind": KIND, "root": cond}


def needs_value_lists(conds) -> bool:
    """True when any of `conds` (conditions, full or bare root; others ignored) has a rule on
    a value-list field (Discipline / Category), whose options are the stored values."""
    for cond in conds:
        if isinstance(cond, dict) and "root" not in cond:
            cond = {"v": CONDITION_VERSION, "kind": KIND, "root": cond}
        if isinstance(cond, dict) and referenced_fields(cond) & set(VALUE_LIST_KEYS):
            return True
    return False


def context(store, project_id: str, *, catalog=None, now: datetime | None = None,
            only_for=None) -> ConditionContext:
    """The project's condition context; one store read for each part. `catalog` defaults to the
    project catalog with Discipline/Category as option lists of the stored values (a read of
    every stored RFI). `only_for`: the conditions the context will compile; when none of them
    uses a value-list field the bare catalog is used (same `version`, so hashes are equal)."""
    if catalog is None:
        catalog = load_catalog(store, project_id)
        if only_for is None or needs_value_lists(only_for):
            catalog = with_value_lists(catalog, store.list_rfis(project_id))
    identity = store.get_acc_identity(project_id)
    return ConditionContext(
        catalog=catalog,
        tag_sets=load_tag_sets(store, project_id),
        connection_user_id=(identity or {}).get("user_id") or None,
        people_names=store.get_people(project_id),
        now_pt=now if now is not None else datetime.now(PT))


# ---------------------------------------------------------------- hashes

def _hash(what: str, payload, cond: dict | None, tag_sets, catalog_version,
          user_id) -> str:
    used = sorted(referenced_tag_sets(cond)) if isinstance(cond, dict) else []
    digests = {t: (tag_sets[t].digest() if t in tag_sets else None) for t in used}
    raw = json.dumps([HASH_VERSION, what, payload, digests, catalog_version, user_id],
                     sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def scope_hash(cond: dict, tag_sets, catalog_version, user_id) -> str:
    """Changes with the scope, a tag set it uses, the catalog version or the connected user;
    the rows' `in_scope` is current while `projects.scope_hash` equals it."""
    return _hash("scope", cond, cond, tag_sets, catalog_version, user_id)


def received_hash(defn: dict, tag_sets, catalog_version, user_id) -> str:
    """As `scope_hash`, for a "Received by NYA" definition (`rfi_derived.received_def_hash`).
    The condition is hashed in its full `{v, kind, root}` form, so a bare root and the same
    condition written in full give one hash (saving an unchanged definition re-derives
    nothing)."""
    cond = _received_condition(defn)
    if isinstance(defn, dict) and cond is not None:
        defn = {**defn, "condition": cond}
    return _hash("received", defn, cond, tag_sets, catalog_version, user_id)


# ---------------------------------------------------------------- scope

def _project(store, project_id: str) -> dict:
    project = store.get_project(project_id)
    if project is None:
        raise KeyError(project_id)
    return project


def scope_predicate(store, project_id: str, ctx: ConditionContext | None = None, *,
                    project: dict | None = None) -> tuple[ScopeFn, str] | CompileError:
    """The compiled scope and its hash, or a `CompileError` (returned) when it can't be used:
    the scope is materialised, so it may not depend on today's date or on Received by NYA.
    `project`: the row the caller already read (saves a round trip)."""
    cond = scope_condition(project if project is not None else _project(store, project_id))
    if ctx is None:
        ctx = context(store, project_id)
    compiled = compile(cond, ctx)
    if isinstance(compiled, CompileError):
        return compiled
    if RECEIVED_KEY in compiled.reads:
        return CompileError((SCOPE_NO_RECEIVED,))
    if compiled.time_dependent:
        return CompileError((SCOPE_NOT_TIMED,))
    return compiled.matches, scope_hash(cond, ctx.tag_sets, ctx.catalog.version,
                                        ctx.connection_user_id)


def ensure_scope(store, project_id: str, ctx: ConditionContext | None = None) -> int | None:
    """Re-scope the project when its scope hash changed. **The caller holds the project's sync
    lock** (sync end, or a sync started by a scope / tag-set save); this never takes it.
    Returns the rows whose `in_scope` changed, or None when the stored rows are current or the
    scope can't be used (then the stored rows are kept and a warning is logged). Unknown
    project -> KeyError. `ctx`: a context the caller already built (else one is built)."""
    project = _project(store, project_id)
    got = scope_predicate(store, project_id, ctx)
    if isinstance(got, CompileError):
        logger.warning("project %s: scope not applied, stored rows kept: %s", project_id,
                       "; ".join(got.messages))
        return None
    fn, h = got
    if h == project.get("scope_hash"):
        return None
    return store.rescope(project_id, fn, h)


def _marked(rows: list[StoredRfi]) -> list[StoredRfi]:
    return [r for r in rows if r.nya_first_seen_at is not None]


def stored_marked_scope_rows(store, project_id: str) -> list[StoredRfi]:
    """The stored in-scope rows that are NYA-marked (`nya_first_seen_at` set), as stored."""
    return _marked(store.scope_rows(project_id))


def live_scope_rows(store, project_id: str, ctx: ConditionContext, *,
                    scope: tuple[ScopeFn, str] | CompileError | None = None
                    ) -> tuple[list[StoredRfi], bool]:
    """The rows in scope for a view request, never writing: the stored rows when their hash is
    current -> `(rows, False)`; else the scope evaluated in-process over every live row ->
    `(rows, True)` (stale: show a warning; the next sync re-scopes). Rows that would newly enter
    scope keep their `became_candidate_at`, as `rescope` does. A scope that can't be used keeps
    the stored rows (stale too). Only NYA-marked rows (`nya_first_seen_at` set) are returned,
    each with its stored `view_group`; the mark is never evaluated here (`ensure_involvement`
    writes it under the sync lock). `scope`: the `scope_predicate` result the caller already
    has (else it is compiled here)."""
    rows, stale = _scope_rows(store, project_id, ctx, scope)
    return _marked(rows), stale


def _scope_rows(store, project_id: str, ctx: ConditionContext, got
                ) -> tuple[list[StoredRfi], bool]:
    project = _project(store, project_id)
    if got is None:
        got = scope_predicate(store, project_id, ctx)
    if isinstance(got, CompileError):
        logger.warning("project %s: scope not usable, stored rows shown: %s", project_id,
                       "; ".join(got.messages))
        return store.scope_rows(project_id), True
    fn, h = got
    stored = store.scope_rows(project_id)
    if h == project.get("scope_hash"):
        return stored, False
    matched = {d["id"] for d in store.list_rfis(project_id) if fn(d)}
    rows = [r for r in stored if r.data["id"] in matched]
    have = {r.data["id"] for r in rows}
    # one batched read for the rows newly in scope (a widening save or rule switch can add
    # thousands before `rescope` runs; one query each would stall every view request)
    for r in store.get_rfis(project_id, matched - have).values():
        if r.deleted_at is not None:
            continue
        rows.append(r)
    rows.sort(key=lambda r: r.data["id"].encode("utf-8"))
    return rows, True


# ---------------------------------------------------------------- received re-derivation

def _received_rule(store, project_id: str, ctx: ConditionContext):
    """The compiled received definition and its hash, or a `CompileError` (returned)."""
    defn = received_definition(store, project_id)
    compiled = compile_received(defn, ctx)
    if isinstance(compiled, CompileError):
        return compiled
    return compiled, received_hash(defn, ctx.tag_sets, ctx.catalog.version,
                                   ctx.connection_user_id)


def rederive_received(store, project_id: str, limit: int | None = REDERIVE_BATCH,
                      ctx: ConditionContext | None = None) -> int:
    """Re-derive "Received by NYA" (v2) from stored activity entries (DB only, never ACC) for
    at most `limit` RFIs (None: every one, in batches of REDERIVE_BATCH until none is left)
    whose `received_def_hash` differs from the current definition's, in scope first. Stores
    the history time (None when no entry matches; the definition's fallback applies when
    read, `history.received_value`) with the hash. Returns the RFIs written; an unusable
    definition writes nothing (0, warning). The legacy `receivedAt` is never touched. `ctx`:
    a context the caller already built (else one is built)."""
    if ctx is None:
        ctx = context(store, project_id)
    rule = _received_rule(store, project_id, ctx)
    if isinstance(rule, CompileError):
        logger.warning("project %s: received definition not applied: %s", project_id,
                       "; ".join(rule.messages))
        return 0
    compiled, h = rule
    done = 0
    while True:
        batch = REDERIVE_BATCH if limit is None else limit - done
        backlog = store.received_backlog(project_id, h, batch) if batch > 0 else {}
        if not backlog:
            return done
        store.set_received_v2(project_id, {rid: (received_at(entries, compiled), h)
                                           for rid, entries in backlog.items()})
        done += len(backlog)
        if limit is not None:
            return done


# ---------------------------------------------------------------- NYA involvement (mark, group)

def involvement_predicate(store, project_id: str, ctx: ConditionContext | None = None
                          ) -> tuple[ScopeFn, str] | CompileError:
    """The received rule on current RFI data (assignee / co-reviewer now; history people
    matching) and its hash (`received_hash`, compared with `projects.involvement_hash`), or a
    `CompileError` (returned) when the rule can't be used."""
    if ctx is None:
        ctx = context(store, project_id)
    rule = _received_rule(store, project_id, ctx)
    if isinstance(rule, CompileError):
        return rule
    return rule[0].matches, rule[1]


def involvement_current(store, project_id: str, ctx: ConditionContext | None = None) -> bool:
    """True when the stored marks / groups were written under the current received rule
    (`projects.involvement_hash`); an unusable rule -> False (stored rows, stale warning).
    Read only: involvement is never evaluated in-process (its history half needs the
    re-derivation)."""
    project = _project(store, project_id)
    got = involvement_predicate(store, project_id, ctx)
    return not isinstance(got, CompileError) and got[1] == project.get("involvement_hash")


def ensure_involvement(store, project_id: str, ctx: ConditionContext | None = None, *,
                       got: tuple[ScopeFn, str] | CompileError | None = None) -> dict | None:
    """The rule-change pass (`store.refresh_involvement`) when the received rule's hash differs
    from `projects.involvement_hash`. **The caller holds the project's sync lock.** Returns
    `{"marked", "regrouped"}`, or None when current or the rule can't be used (stored marks
    kept, a warning). Unknown project -> KeyError. `got`: the `involvement_predicate` result
    the caller already has (else it is compiled here)."""
    project = _project(store, project_id)
    if got is None:
        got = involvement_predicate(store, project_id, ctx)
    if isinstance(got, CompileError):
        logger.warning("project %s: received rule not applied to the NYA marks, stored rows "
                       "kept: %s", project_id, "; ".join(got.messages))
        return None
    fn, h = got
    if h == project.get("involvement_hash"):
        return None
    return store.refresh_involvement(project_id, fn, h)


def apply_rules(store, project_id: str, ctx: ConditionContext | None = None, *,
                rederive_limit: int | None) -> dict:
    """The rule pipeline (R7), in order: (1) re-derive received dates from stored history:
    every one when the involvement hash is stale (a rule change: the marks' history half is
    complete before the groups), else at most `rederive_limit` (None: every one); (2)
    `ensure_involvement`; (3) `ensure_scope`. **The caller holds the project's sync lock.**
    Returns `{"received_rederived", "marked", "regrouped", "rescoped"}`."""
    if ctx is None:
        ctx = context(store, project_id)
    got = involvement_predicate(store, project_id, ctx)
    stale = (isinstance(got, CompileError)
             or got[1] != _project(store, project_id).get("involvement_hash"))
    n = rederive_received(store, project_id, limit=None if stale else rederive_limit, ctx=ctx)
    inv = ensure_involvement(store, project_id, ctx, got=got) or {}
    rescoped = ensure_scope(store, project_id, ctx)
    return {"received_rederived": int(n or 0), "marked": int(inv.get("marked", 0)),
            "regrouped": int(inv.get("regrouped", 0)), "rescoped": int(rescoped or 0)}


# ---------------------------------------------------------------- mode, tag sets in use

_RETIRED_MODE_LOGGED: set[str] = set()
_RETIRED_MODE_LOCK = threading.Lock()


def effective_mode(project: dict) -> str:
    """Always `conditions` (the legacy and shadow modes are retired). A project row still on
    `legacy` / `shadow` (the column default until the schema contract) is served the conditions
    path, logged at ERROR once per process and project (admin health shows the row's mode;
    fix: `projects_cli set-conditions-mode`)."""
    mode = (project or {}).get("conditions_mode") or "legacy"
    if project and mode != "conditions":
        pid = str(project.get("id") or "")
        with _RETIRED_MODE_LOCK:
            first = pid not in _RETIRED_MODE_LOGGED
            _RETIRED_MODE_LOGGED.add(pid)
        if first:
            logger.error("project %s is in retired conditions mode %r: served in conditions "
                         "mode; run projects_cli set-conditions-mode --project %s",
                         pid, mode, pid)
    return "conditions"


def tag_sets_in_use(store, project_id: str) -> set[str]:
    """Tag set ids referenced by the scope, the received definition and every view's (shared
    and private, any owner) filter and base filter (include / review)."""
    conds = [scope_condition(_project(store, project_id)),
             _received_condition(received_definition(store, project_id))]
    for view in store.list_all_views(project_id, KIND):
        conds.append(view.get("filter"))
        base = view.get("base_filter")
        if isinstance(base, dict):
            conds += [base.get("include"), base.get("review")]
    return {t for c in conds if isinstance(c, dict) for t in referenced_tag_sets(c)}
