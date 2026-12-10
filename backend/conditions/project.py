"""Glue between the pure condition engine and one project's stored settings: the condition
context, the scope as a condition, the scope / received-definition hashes, the materialised
`rfis.in_scope` (re-scoped under the sync lock) and the read-only stale fallback for views.

Everything project-specific is read from the store (`projects.scope`, `projects.scope_hash`,
`projects.conditions_mode`, the `tag_sets:rfi` / `received:rfi` settings documents, views);
nothing about a particular project lives in code.

Per document kind (`kind`, default "rfi": every RFI caller is unchanged). Submittals keep their
scope in the `scope:submittal` settings document (`item_kind_state.scope`, its own version;
never `projects.scope`), their tag sets in `tag_sets:submittal` and their hashes in
`item_kind_state`; no saved scope = every item (never the RFI legacy rule). They have no
received definition (Received by NYA comes from the review steps) and their involvement is the
stored mark (`nya_first_seen_at`), re-derived from stored parties when NYA's party set or the
scope changes (`apply_rules(kind="submittal")`, store only, never a source).
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import logging
import threading
from collections.abc import Callable
from datetime import datetime

from backend import item_kinds, nya_parties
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
SUBMITTAL = "submittal"
LEGACY_SCOPE_KIND = "assigned_to_connection"
HASH_VERSION = 1

SCOPE_NOT_TIMED = "The scope can't depend on today's date (dates or days open)"
SCOPE_NO_RECEIVED = "The scope can't use Received by NYA"
# A submittal's scope is evaluated on the stored record (the sync and the re-derive): people
# (names resolved per view) and NYA's derived values are not there.
SCOPE_RECORD_ONLY = ("The submittal scope can use only the submittal's own fields (not people, "
                     "NYA's dates or files)")
REDERIVE_BATCH = 2000



# ---------------------------------------------------------------- settings as conditions

def _legacy_scope(statuses) -> dict:
    return {"v": CONDITION_VERSION, "kind": KIND, "root": {"all": [
        {"field": "status", "op": "in", "values": list(statuses)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]}}


def all_items(kind: str) -> dict:
    """The explicit "every item" condition of a kind."""
    return {"v": CONDITION_VERSION, "kind": kind, "root": {"all": []}}


def kind_scope_condition(value, kind: str) -> dict:
    """A non-RFI kind's scope from its stored `scope:<kind>` value (a full condition, or
    `{kind: cond}`); nothing usable stored -> every item (never the RFI legacy rule)."""
    cond = None
    if isinstance(value, dict):
        if isinstance(value.get(kind), dict):
            cond = value[kind]
        elif "root" in value:
            cond = value
    if not isinstance(cond, dict):
        return all_items(kind)
    if "root" not in cond:
        cond = {"v": CONDITION_VERSION, "kind": kind, "root": cond}
    return copy.deepcopy(cond)


def scope_condition(project: dict, *, kind: str = KIND, value=None) -> dict:
    """The project's scope as a condition: `projects.scope = {"rfi": cond}` -> cond; the legacy
    `{"kind": "assigned_to_connection", "statuses": [...]}` -> `status in statuses AND assignedTo
    in [connection]`; anything else -> that rule with the open statuses (today's default).
    Another kind: from its stored `scope:<kind>` value (`value`, see `kind_scope_condition`;
    `project` is not read)."""
    if kind != KIND:
        return kind_scope_condition(value, kind)
    scope = (project or {}).get("scope")
    if isinstance(scope, dict):
        if isinstance(scope.get(KIND), dict):
            return copy.deepcopy(scope[KIND])
        statuses = scope.get("statuses")
        if scope.get("kind") == LEGACY_SCOPE_KIND and isinstance(statuses, list):
            return _legacy_scope(statuses)
    return _legacy_scope(OPEN_STATUSES)


def stored_scope(store, project_id: str, kind: str) -> dict:
    """A non-RFI kind's scope condition as stored (`scope:<kind>`; none -> every item)."""
    return kind_scope_condition(store.get_settings_doc(project_id, f"scope:{kind}")["value"],
                                kind)


def load_tag_sets(store, project_id: str, *, kind: str = KIND) -> dict[str, TagSet]:
    """id -> TagSet from the `tag_sets:<kind>` document (absent -> none). An entry that can't be
    read is skipped with a warning (leaves naming it then fail to compile, never crash)."""
    value = store.get_settings_doc(project_id, f"tag_sets:{kind}")["value"] or []
    out: dict[str, TagSet] = {}
    for raw in value if isinstance(value, list) else []:
        try:
            ts = TagSet.from_json(raw)
        except ValueError as e:
            logger.warning("project %s: a stored tag set was skipped: %s", project_id, e)
            continue
        out[ts.id] = ts
    return out


def received_definition(store, project_id: str, *, kind: str = KIND) -> dict | None:
    """The `received:rfi` document, or the default definition when none is stored. RFI-only:
    another kind has none (None; submittals derive Received by NYA from review steps)."""
    if kind != KIND:
        return None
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


_STORED = object()  # `context(nya=...)` default: the stored document


def context(store, project_id: str, *, catalog=None, now: datetime | None = None,
            only_for=None, kind: str = KIND, nya=_STORED) -> ConditionContext:
    """The project's condition context; one store read for each part. `catalog` defaults to the
    project catalog with Discipline/Category as option lists of the stored values (a read of
    every stored RFI). `only_for`: the conditions the context will compile; when none of them
    uses a value-list field the bare catalog is used (same `version`, so hashes are equal).
    Another kind: that kind's catalog (no value lists) and tag sets. `nya`: "What counts as
    NYA" (`nya_parties.NyaSet`; default the stored document, None while absent)."""
    if kind != KIND:
        identity = store.get_acc_identity(project_id)
        return ConditionContext(
            catalog=catalog if catalog is not None else load_catalog(store, project_id, kind),
            tag_sets=load_tag_sets(store, project_id, kind=kind),
            connection_user_id=(identity or {}).get("user_id") or None,
            people_names=store.get_people(project_id),
            now_pt=now if now is not None else datetime.now(PT), kind=kind,
            nya=_load_nya(store, project_id, identity, nya))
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
        now_pt=now if now is not None else datetime.now(PT),
        nya=_load_nya(store, project_id, identity, nya))


def _load_nya(store, project_id: str, identity, nya):
    """The context's `NyaSet`: the stored "What counts as NYA" (None while it is absent),
    `nya` when the caller passes a resolved set (a preview), None when it passes None."""
    if nya is not _STORED:
        return nya
    return nya_parties.load(store, project_id,
                            connection_id=(identity or {}).get("user_id") or None,
                            identity_read=False)


# ---------------------------------------------------------------- hashes

def _hash(what: str, payload, cond: dict | None, tag_sets, catalog_version,
          user_id) -> str:
    used = sorted(referenced_tag_sets(cond)) if isinstance(cond, dict) else []
    digests = {t: (tag_sets[t].digest() if t in tag_sets else None) for t in used}
    raw = json.dumps([HASH_VERSION, what, payload, digests, catalog_version, user_id],
                     sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def scope_hash(cond: dict, tag_sets, catalog_version, user_id, *, nya=None,
               today=None) -> str:
    """Changes with the scope, a tag set it uses, the catalog version or the connected user;
    the rows' `in_scope` is current while `projects.scope_hash` equals it. `nya`: the
    context's `NyaSet`; its hash (as of `today`) joins only when the scope uses
    `{"ref": "nya"}` and the set is saved (otherwise today's hash, byte for byte)."""
    h = _hash("scope", cond, cond, tag_sets, catalog_version, user_id)
    if nya is not None and nya_parties.uses_nya_ref(cond):
        h = hashlib.sha1(f"{h}:nya:{nya.hash(today)}".encode()).hexdigest()
    return h


def received_hash(defn: dict, tag_sets, catalog_version, user_id, *,
                  nya=None, today=None) -> str:
    """As `scope_hash`, for a "Received by NYA" definition (`rfi_derived.received_def_hash`).
    The condition is hashed in its full `{v, kind, root}` form, so a bare root and the same
    condition written in full give one hash (saving an unchanged definition re-derives
    nothing). `nya`: the context's `NyaSet`; its hash joins only when the definition uses
    `{"ref": "nya"}` and the set is saved (otherwise the hash is today's, byte for byte); it
    is taken as of `today` (Pacific), so a removal day passing re-derives."""
    cond = _received_condition(defn)
    if isinstance(defn, dict) and cond is not None:
        defn = {**defn, "condition": cond}
    h = _hash("received", defn, cond, tag_sets, catalog_version, user_id)
    if nya is not None and nya_parties.uses_nya_ref(cond):
        h = hashlib.sha1(f"{h}:nya:{nya.hash(today)}".encode()).hexdigest()
    return h


def received_hash_for(defn: dict, ctx: ConditionContext) -> str:
    """`received_hash` of `defn` in `ctx` (tag sets, catalog, connection, NYA set)."""
    return received_hash(defn, ctx.tag_sets, ctx.catalog.version, ctx.connection_user_id,
                         nya=ctx.nya, today=_ctx_day(ctx))


def _ctx_day(ctx: ConditionContext):
    """The Pacific day a context judges removal days by (its `now_pt`)."""
    now = getattr(ctx, "now_pt", None)
    return now.astimezone(PT).date() if isinstance(now, datetime) and now.tzinfo else (
        now.date() if isinstance(now, datetime) else None)


# ---------------------------------------------------------------- scope

def _project(store, project_id: str) -> dict:
    project = store.get_project(project_id)
    if project is None:
        raise KeyError(project_id)
    return project


def _kind_scope_predicate(store, project_id: str, ctx, kind: str
                          ) -> tuple[ScopeFn, str] | CompileError:
    from backend.submittal_fields import DERIVED_KEYS, PARTY_KEYS

    cond = stored_scope(store, project_id, kind)
    if ctx is None:
        ctx = context(store, project_id, kind=kind)
    compiled = compile(cond, ctx)
    if isinstance(compiled, CompileError):
        return compiled
    if compiled.reads & (DERIVED_KEYS | PARTY_KEYS):
        return CompileError((SCOPE_RECORD_ONLY,))
    if compiled.time_dependent:
        return CompileError((SCOPE_NOT_TIMED,))
    return compiled.matches, scope_hash(cond, ctx.tag_sets, ctx.catalog.version,
                                        ctx.connection_user_id, nya=ctx.nya,
                                        today=_ctx_day(ctx))


def scope_predicate(store, project_id: str, ctx: ConditionContext | None = None, *,
                    project: dict | None = None, kind: str = KIND
                    ) -> tuple[ScopeFn, str] | CompileError:
    """The compiled scope and its hash, or a `CompileError` (returned) when it can't be used:
    the scope is materialised, so it may not depend on today's date or on Received by NYA.
    `project`: the row the caller already read (saves a round trip). Another kind: its
    `scope:<kind>` condition over the stored record (`SCOPE_RECORD_ONLY`)."""
    if kind != KIND:
        return _kind_scope_predicate(store, project_id, ctx, kind)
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
                                        ctx.connection_user_id, nya=ctx.nya,
                                        today=_ctx_day(ctx))


def ensure_scope(store, project_id: str, ctx: ConditionContext | None = None, *,
                 kind: str = KIND) -> int | None:
    """Re-scope the project when its scope hash changed. **The caller holds the project's sync
    lock** (sync end, or a sync started by a scope / tag-set save); this never takes it.
    Returns the rows whose `in_scope` changed, or None when the stored rows are current or the
    scope can't be used (then the stored rows are kept and a warning is logged). Unknown
    project -> KeyError. `ctx`: a context the caller already built (else one is built)."""
    if kind != KIND:
        return _ensure_kind_scope(store, project_id, ctx, kind)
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


def _ensure_kind_scope(store, project_id: str, ctx, kind: str) -> int | None:
    _project(store, project_id)
    got = scope_predicate(store, project_id, ctx, kind=kind)
    if isinstance(got, CompileError):
        logger.warning("project %s: %s scope not applied, stored rows kept: %s", project_id,
                       kind, "; ".join(got.messages))
        return None
    fn, h = got
    if h == store.get_kind_state(project_id, kind).get("scope_hash"):
        return None
    ids = {item.id for item, _ in store.submittal_rederive_rows(project_id) if fn(item.data)}
    return store.set_submittal_scope(project_id, ids, scope_hash=h)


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

def _received_rule(store, project_id: str, ctx: ConditionContext, defn: dict | None = None):
    """The compiled received definition (`defn`, else the stored one) and its hash, or a
    `CompileError` (returned)."""
    if defn is None:
        defn = received_definition(store, project_id)
    compiled = compile_received(defn, ctx)
    if isinstance(compiled, CompileError):
        return compiled
    return compiled, received_hash_for(defn, ctx)


def rederive_received_dry_run(store, project_id: str, ctx: ConditionContext | None = None, *,
                              defn: dict | None = None
                              ) -> dict[str, tuple[datetime | None, datetime | None]] | CompileError:
    """What re-deriving "Received by NYA" would change, writing nothing (the NYA-parties
    preview): every RFI with stored activity entries evaluated with `defn` (else the stored
    definition) in `ctx` (pass `context(..., nya=<proposed set>)`), compared with its stored
    `received_at_v2`. Returns `rfi_id -> (stored, new)` for the RFIs whose history time
    differs (a None -> time: newly found in history), or the `CompileError` (returned)."""
    if ctx is None:
        ctx = context(store, project_id)
    rule = _received_rule(store, project_id, ctx, defn)
    if isinstance(rule, CompileError):
        return rule
    compiled = rule[0]
    entries = store.received_backlog(project_id, "", 2 ** 31 - 1)  # "" matches no stored hash
    stored = store.rfi_received(project_id, list(entries))
    out: dict[str, tuple[datetime | None, datetime | None]] = {}
    for rid, log in entries.items():
        before = (stored.get(rid) or {}).get("receivedAtV2")
        after = received_at(log, compiled)
        if before != after:
            out[rid] = (before, after)
    return out


def preview_marks(store, project_id: str, ctx: ConditionContext, *, defn: dict
                  ) -> tuple[list[str], list[str]] | CompileError:
    """What applying `defn` in `ctx` would mark, writing nothing (the NYA-parties preview):
    `(newly, moved)`. `newly`: the unmarked live RFIs the apply's two passes would mark: a
    received date found in history (re-derived, else the stored one: `set_received_v2`
    marks every date it writes) or the rule on current data (`refresh_involvement`).
    `moved`: RFIs whose stored received date would change. Sorted ids."""
    rule = _received_rule(store, project_id, ctx, defn)
    if isinstance(rule, CompileError):
        return rule
    diff = rederive_received_dry_run(store, project_id, ctx, defn=defn)
    if isinstance(diff, CompileError):
        return diff
    rows = store.list_rfis(project_id)
    derived = store.get_rfi_derived(project_id, [d["id"] for d in rows]) if rows else {}
    newly = []
    for data in rows:
        rid = data["id"]
        e = derived.get(rid) or {}
        if e.get("nyaFirstSeenAt") is not None:
            continue
        received = diff[rid][1] if rid in diff else e.get("receivedAtV2")
        if received is not None or rule[0].matches(copy.deepcopy(data)):
            newly.append(rid)
    moved = sorted(r for r, (b, _a) in diff.items() if b is not None)
    return sorted(newly), moved


def rederive_received(store, project_id: str, limit: int | None = REDERIVE_BATCH,
                      ctx: ConditionContext | None = None, *, dry_run: bool = False,
                      defn: dict | None = None):
    """Re-derive "Received by NYA" (v2) from stored activity entries (DB only, never ACC) for
    at most `limit` RFIs (None: every one, in batches of REDERIVE_BATCH until none is left)
    whose `received_def_hash` differs from the current definition's, in scope first. Stores
    the history time (None when no entry matches; the definition's fallback applies when
    read, `history.received_value`) with the hash. Returns the RFIs written; an unusable
    definition writes nothing (0, warning). The legacy `receivedAt` is never touched. `ctx`:
    a context the caller already built (else one is built). `dry_run`: nothing written,
    returns `rederive_received_dry_run(..., defn=defn)` (changed ids -> (stored, new); `limit`
    ignored)."""
    if dry_run:
        return rederive_received_dry_run(store, project_id, ctx, defn=defn)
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

# The stored groups depend on the received rule and on the group rule (`rfi_rules.view_group`);
# a change of the group rule bumps this tag, so every project's `involvement_hash` goes stale
# and the next sync's rule pass regroups every stored RFI once. Never part of `received_hash`
# (that would re-derive every received date for nothing). ":g2" = #53.
GROUP_RULE_TAG = ":g2"


def involvement_predicate(store, project_id: str, ctx: ConditionContext | None = None, *,
                          kind: str = KIND) -> tuple[ScopeFn, str] | CompileError:
    """The received rule on current RFI data (assignee / co-reviewer now; history people
    matching) and its hash (`received_hash`, compared with `projects.involvement_hash`), or a
    `CompileError` (returned) when the rule can't be used. Submittals: involvement is the
    stored mark (a predicate over a `SubmittalRow` / `StoredSubmittal`) and the hash of NYA's
    stored party set (`item_kind_state.involvement_hash`)."""
    if kind != KIND:
        from backend import submittal_parties

        def marked(row) -> bool:
            item = getattr(row, "item", row)
            return getattr(item, "nya_first_seen_at", None) is not None
        return marked, submittal_parties.party_hash(
            submittal_parties.stored_nya_parties(store, project_id))
    if ctx is None:
        ctx = context(store, project_id)
    rule = _received_rule(store, project_id, ctx)
    if isinstance(rule, CompileError):
        return rule
    return rule[0].matches, involvement_hash(rule[1], ctx)


def involvement_hash(received: str, ctx: ConditionContext) -> str:
    """`projects.involvement_hash`: the received hash + `GROUP_RULE_TAG`, + the NYA set's
    hash only while "What counts as NYA" is saved (`ctx.nya`; absent: today's value, so no
    project regroups for this release)."""
    h = f"{received}{GROUP_RULE_TAG}"
    return h if ctx.nya is None else f"{h}:n{ctx.nya.hash(_ctx_day(ctx))[:16]}"


def involvement_current(store, project_id: str, ctx: ConditionContext | None = None, *,
                        kind: str = KIND) -> bool:
    """True when the stored marks / groups were written under the current received rule
    (`projects.involvement_hash`); an unusable rule -> False (stored rows, stale warning).
    Read only: involvement is never evaluated in-process (its history half needs the
    re-derivation). Submittals: NYA's party set is the one last applied."""
    if kind != KIND:
        got = involvement_predicate(store, project_id, kind=kind)
        return got[1] == store.get_kind_state(project_id, kind).get("involvement_hash")
    project = _project(store, project_id)
    got = involvement_predicate(store, project_id, ctx)
    return not isinstance(got, CompileError) and got[1] == project.get("involvement_hash")


def ensure_involvement(store, project_id: str, ctx: ConditionContext | None = None, *,
                       got: tuple[ScopeFn, str] | CompileError | None = None,
                       kind: str = KIND) -> dict | None:
    """The rule-change pass (`store.refresh_involvement`) when the received rule's hash differs
    from `projects.involvement_hash`. **The caller holds the project's sync lock.** Returns
    `{"marked", "regrouped"}`, or None when current or the rule can't be used (stored marks
    kept, a warning). Unknown project -> KeyError. `got`: the `involvement_predicate` result
    the caller already has (else it is compiled here)."""
    if kind != KIND:
        if involvement_current(store, project_id, kind=kind):
            return None
        out = apply_rules(store, project_id, rederive_limit=None, kind=kind)
        return {"marked": out["marked"], "regrouped": out["regrouped"]}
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
                rederive_limit: int | None, kind: str = KIND, **kw) -> dict:
    """The rule pipeline (R7), in order: (1) re-derive received dates from stored history:
    every one when the involvement hash is stale (a rule change: the marks' history half is
    complete before the groups), else at most `rederive_limit` (None: every one); (2)
    `ensure_involvement`; (3) `ensure_scope`. **The caller holds the project's sync lock.**
    Returns `{"received_rederived", "marked", "regrouped", "rescoped"}`. Submittals: see
    `apply_submittal_rules` (`kw` goes there; the caller holds the SUBMITTAL sync lock)."""
    if kind != KIND:
        if not kw.get("dry_run") and item_kinds.RFI not in item_kinds.enabled_kinds(
                _project(store, project_id)):
            note_members(store, project_id)  # RFIs off: the submittal pass notes members
        return apply_submittal_rules(store, project_id, ctx, **kw)
    if ctx is None:
        ctx = context(store, project_id)
    if ctx.nya is not None and note_members(store, project_id):
        # members found / left join the set used below (the catalog is kept)
        ctx = dataclasses.replace(ctx, nya=nya_parties.load(
            store, project_id, connection_id=ctx.connection_user_id, identity_read=False))
    got = involvement_predicate(store, project_id, ctx)
    stale = (isinstance(got, CompileError)
             or got[1] != _project(store, project_id).get("involvement_hash"))
    n = rederive_received(store, project_id, limit=None if stale else rederive_limit, ctx=ctx)
    inv = ensure_involvement(store, project_id, ctx, got=got) or {}
    rescoped = ensure_scope(store, project_id, ctx)
    return {"received_rederived": int(n or 0), "marked": int(inv.get("marked", 0)),
            "regrouped": int(inv.get("regrouped", 0)), "rescoped": int(rescoped or 0)}


def note_members(store, project_id: str) -> bool:
    """`nya_parties.note_members` (members found / left, audited `nya_member_found`) under the
    caller's sync lock; True when the remembered members changed. Never fails the pass."""
    try:
        before = nya_parties.known_members(store, project_id)
        found = nya_parties.note_members(store, project_id,
                                         today=datetime.now(PT).date())
        return bool(found) or nya_parties.known_members(store, project_id) != before
    except Exception:  # noqa: BLE001 - bookkeeping only: the rules still apply
        logger.warning("project %s: NYA members not noted", project_id, exc_info=True)
        return False


# ---------------------------------------------------------------- submittal rules

def _stored_scope_fn(store, project_id: str) -> ScopeFn:
    """The stored `in_scope` flags as a predicate over the record (`data["id"]`): a scope
    that can't be used keeps them (new items count in)."""
    out = {item.id for item, _ in store.submittal_rederive_rows(project_id) if not item.in_scope}
    return lambda data: (data or {}).get("id") not in out


def preview_submittal_parties(store, project_id: str, doc, *,
                              removed_picks=frozenset(), now=None) -> dict:
    """The submittal half of the NYA-parties preview: `apply_submittal_rules(dry_run=True)`
    with NYA's parties from the proposed document `doc` (`removed_picks`: picks the proposal
    drops, whose marks the confirm would undo; never members who left). Nothing written."""
    from backend import submittal_parties

    setup = submittal_parties.setup_from_doc(store, project_id, doc)
    return apply_submittal_rules(store, project_id, setup=sorted(setup),
                                 removed_setup=frozenset(removed_picks), dry_run=True, now=now)


def submittal_scope_fn(store, project_id: str, ctx: ConditionContext | None = None
                       ) -> tuple[ScopeFn, str | None]:
    """The submittal scope predicate over the stored record and its hash; a scope that can't
    be used -> the stored flags and None (logged: the stored rows are kept)."""
    got = scope_predicate(store, project_id, ctx, kind=SUBMITTAL)
    if isinstance(got, CompileError):
        logger.warning("project %s: submittal scope not applied, stored flags kept: %s",
                       project_id, "; ".join(got.messages))
        return _stored_scope_fn(store, project_id), None
    return got


def apply_submittal_rules(store, project_id: str, ctx: ConditionContext | None = None, *,
                          setup=None, removed_setup=frozenset(), dry_run: bool = False,
                          now=None) -> dict:
    """Store only (never a source): re-derive every stored submittal's mark, group, received /
    responded dates and scope flag from its stored parties and revisions, with NYA's parties
    = the stored account parties ∪ the setup parties (`setup`: a new setup value, else the
    stored config). `removed_setup`: setup parties just removed (their marks are undone where
    nothing else holds them); a real pass on the stored setup adds the stored
    `pendingRemovals` and clears them once done. Then stores the party-set and scope hashes. `dry_run`: counts
    only, nothing written. **The caller holds the submittal sync lock** (class 4) unless
    `dry_run`. Returns `{"marked", "unmarked", "regrouped", "rescoped", "revisionRows"}`
    (`revisionRows`: the revision rows planned, migration 26)."""
    from backend import submittal_parties
    from backend.sync_submittals import rederive_submittals

    _project(store, project_id)
    pending = frozenset()
    if not dry_run and setup is None:
        # removed picks a confirm stored (`pendingRemovals`): undone here, then cleared
        pending = nya_parties.pending_removals(nya_parties.stored_doc(store, project_id)
                                               .get("value"))
        removed_setup = frozenset(removed_setup) | pending
    if setup is None:
        setup_set = submittal_parties.setup_parties(store, project_id)
        nya = submittal_parties.stored_nya_parties(store, project_id)
    else:
        nya = submittal_parties.stored_nya_parties(store, project_id, setup=setup)
        setup_set = submittal_parties.normalize_setup(setup)
    fn, h = submittal_scope_fn(store, project_id, ctx)
    out = rederive_submittals(store, project_id, nya=nya, setup_parties=setup_set,
                              scope_pred=fn, now=now, removed_setup=frozenset(removed_setup),
                              dry_run=dry_run)
    if not dry_run:
        fields = {"involvement_hash": submittal_parties.party_hash(nya)}
        if h is not None:
            fields["scope_hash"] = h
        store.set_kind_state(project_id, SUBMITTAL, **fields)
        if pending:
            nya_parties.clear_pending(store, project_id, pending)
    return {k: int(out.get(k, 0))
            for k in ("marked", "unmarked", "regrouped", "rescoped", "revisionRows")}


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


def tag_sets_in_use(store, project_id: str, *, kind: str = KIND) -> set[str]:
    """Tag set ids referenced by the scope, the received definition and every view's (shared
    and private, any owner) filter and base filter (include / review), of one kind."""
    if kind != KIND:
        _project(store, project_id)
        conds = [stored_scope(store, project_id, kind)]
    else:
        conds = [scope_condition(_project(store, project_id)),
                 _received_condition(received_definition(store, project_id))]
    from backend.conditions import presets  # lazy: keeps this module's imports light
    labels: set[str] = set()
    for view in store.list_all_views(project_id, kind):
        conds.append(view.get("filter"))
        base = view.get("base_filter")
        conds += presets.base_conditions(base)
        labels |= presets.base_tag_set_ids(base)
    return labels | {t for c in conds if isinstance(c, dict) for t in referenced_tag_sets(c)}


# ---------------------------------------------------------------- tag set save preview

MOVE_STATES = {"include": "included", "review": "review", None: "not listed"}
MOVES_LISTED = 200  # RFI numbers listed per view (the rest counted in `more`)


class TagSetMoveError(ValueError):
    """A view whose rule can't be used with the new tag sets (e.g. a label outside the new
    range): the save is refused; `view` names it."""

    def __init__(self, view: str, message: str):
        super().__init__(message)
        self.view = view
        self.message = message


def _view_state(view: dict, ctx: ConditionContext):
    """data -> "include" | "review" | None for one view (its filter AND its base rule; no
    decisions), or the compile messages when the view can't be used in `ctx`."""
    from backend.conditions.engine import compile_base  # lazy, as presets
    filt = compile(view["filter"], ctx) if view.get("filter") is not None else None
    if isinstance(filt, CompileError):
        return list(filt.messages)
    base_def = view.get("base_filter")
    base = compile_base(base_def, ctx) if base_def is not None else None
    if isinstance(base, CompileError):
        return list(base.messages)

    def state(data: dict):
        if filt is not None and not filt.matches(data):
            return None
        return base.bucket(data) if base is not None else "include"
    return state


def tag_set_moves(views: list[dict], rows: list[dict], old: ConditionContext,
                  new: ConditionContext, *, in_old: Callable[[dict], bool] | None = None,
                  in_new: Callable[[dict], bool] | None = None) -> dict:
    """What saving new tag sets would change (Tags settings save preview): per view, the RFIs
    (`rows` = engine data of the RFIs in scope with the old or the new tag sets) whose bucket
    (included / review / not listed, before Accept/Reject decisions) differs between the `old`
    and the `new` context. `in_old` / `in_new`: whether a row is in the project scope with the
    old / new tag sets (the scope can name tags too; out of scope = not listed; None = every
    row). Names and
    RFI numbers only, never ids: `{rfis, views, moves: [{view, count, rfis: [{number, from,
    to}], more}]}` (top `rfis` = distinct RFIs moving in any view). TagSetMoveError when a view
    compiles today and not with the new tag sets; a view that can't be used today is skipped
    (it lists nothing either way)."""
    out, moved = [], set()
    for view in views:
        before = _view_state(view, old)
        if not callable(before):
            continue
        after = _view_state(view, new)
        if not callable(after):
            raise TagSetMoveError(view.get("name") or "", (after or [""])[0])
        changes = []
        for data in rows:
            a = before(data) if in_old is None or in_old(data) else None
            b = after(data) if in_new is None or in_new(data) else None
            if a != b:
                number = data.get("customIdentifier") or data.get("number") or ""
                changes.append((str(number), a, b))
                moved.add(data.get("id"))
        if not changes:
            continue
        changes.sort(key=lambda c: c[0])
        out.append({"view": view.get("name") or "", "count": len(changes),
                    "rfis": [{"number": n, "from": MOVE_STATES[a], "to": MOVE_STATES[b]}
                             for n, a, b in changes[:MOVES_LISTED]],
                    "more": max(0, len(changes) - MOVES_LISTED)})
    return {"rfis": len(moved), "views": len(out), "moves": out}
