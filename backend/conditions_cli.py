"""Condition builder, UCSF migration: write today's rules as data, check received dates, switch mode.

CLI (run from the repo root):
  python -m backend.conditions_cli migrate-legacy --project <id> [--dry-run] [--replace]
      [--out backups/conditions-<id>.json]
  python -m backend.conditions_cli received-check --project <id> [--live] [--sample 300]
  python -m backend.conditions_cli mode --project <id> legacy|shadow|conditions [--confirm]
  python -m backend.conditions_cli inc-rule --project <id> [--confirm] [--by <upn>]
  python -m backend.conditions_cli rules --project <id> save --out <file>
  python -m backend.conditions_cli rules --project <id> template --out <file>
  python -m backend.conditions_cli rules --project <id> switch --from <file> [--confirm]
      [--by <upn>] [--backup backups/rules-<id>-<UTC stamp>.json]

`migrate-legacy` writes the `inc` tag set, the scope, the received definition, the views
`inc-1`..`inc-6` (from the saved INC configs), their decisions (tombstones too; a decision keeps
a new signature only while its legacy one is still fresh) and copies the visits `INC n` ->
`inc-n`. It refuses when any view exists unless `--replace` (only while the project is in legacy
mode), and it NEVER changes the mode. Run it while no one is deciding: a decision made between
reading the plan and writing it is not copied (`snapshot_cli prove --axis conditions` shows it;
rerunning with `--replace`, still in legacy mode, recovers that and a partly written run).
`--dry-run` writes nothing and prints the plan. `received-check` compares the stored "received by"
date with the condition engine's (DB only; `--live` also reads activity logs from ACC, read-only);
exit 0 = no differences, 1 otherwise. `mode` prints the shadow counters first and changes the mode
(audited) only with `--confirm`. Unknown project -> exit 2.

`inc-rule` (DB only): views inc-1..inc-6 still on the rule `migrate-legacy` wrote before
2026-12-03 get the current one ("a doubt only on a mismatch"); without `--confirm` it prints per
view the RFIs that move (review -> include) and writes nothing. Idempotent; all due views are
updated in one transaction (each a versioned, audited `view_updated`; any view changed since the
check -> exit 1, nothing written); decision signatures are unchanged (same fields read).

`rules` (R7, DB only): `save` writes the project's scope document and effective received
definition (with their versions) to `--out`; `template` writes the default rules (empty scope,
assignee-or-co-reviewer received rule). `switch --from <file>` prints the difference and writes
nothing unless `--confirm`; with it, it takes the project's sync lock (waits up to 30 min; never
free -> exit 1, nothing written), saves the current rules to `--backup`, writes the scope then
the received definition (audited, `--by`), applies them (re-derive every received date,
regroup, rescope) and prints the counts. Rollback = `switch --from <backup> --confirm` (NYA
marks stay). Refused (exit 2): unknown project, mode not `conditions`, invalid file.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from backend import activity
from backend.conditions import history
from backend.conditions import project as cp
from backend.conditions.engine import compile as compile_condition
from backend.conditions.engine import compile_base
from backend.conditions.fields import RECEIVED_KEY
from backend.conditions.history import DEFAULT_RECEIVED, check_received_definition
from backend.conditions.model import CONDITION_VERSION, CompileError
from backend.conditions.tags import TagSet
from backend.conditions_legacy import (LEGACY_TAG_SET, legacy_base_filter,
                                       legacy_base_filter_v1, legacy_received, legacy_scope,
                                       legacy_signature_fresh, legacy_view)
from backend.named_fields import INCREMENT, IncrementField, NamedField, increment_field
from backend.history import trim_activity
from backend.store import CONDITIONS_MODES, ViewDecision

INCS = range(1, 7)
BY = "migrate-legacy"
KIND = "rfi"
RULES_BY = "conditions_cli"
RULES_KEYS = ("scope", "received:rfi")
RULES_LOCK_WAIT = 1800.0  # a rule switch waits up to 30 min for a running sync / backfill
RULES_LOCK_RETRY = 10.0


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _client_for(store, project_id: str):
    """The project's ACC client (live `received-check` only; read-only calls)."""
    from backend.acc.client import AccClient
    from backend.settings import Settings

    project = store.get_project(project_id)
    platform = (project.get("connector_settings") or {}).get("project_id")
    return AccClient(Settings.from_env(require_entra=False), store, project_id, platform)


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


# ---------------------------------------------------------------- migrate-legacy

def _increment(catalog) -> IncrementField:
    """The project's Increment field, found by name; none or several -> ValueError (refused,
    nothing written: the INC rules need it)."""
    inc = increment_field(catalog)
    if inc.key is None:
        raise ValueError(NamedField(INCREMENT, None, inc.problem).describe())
    return inc


def _plan(store, pid: str) -> dict:
    """Everything `migrate_legacy` would write; compiled and checked before any write."""
    ctx = cp.context(store, pid)
    inc = _increment(ctx.catalog)
    ctx = dataclasses.replace(ctx, tag_sets={LEGACY_TAG_SET["id"]: TagSet.from_json(LEGACY_TAG_SET)})
    saved = store.get_config(pid, "increments") or {}
    views, bases = [], {}
    for n in INCS:
        view = legacy_view(n, saved.get(f"INC {n}"), ctx.catalog, increment_key=inc.key)
        base = compile_base(view["base_filter"], ctx)
        if isinstance(base, CompileError):
            raise ValueError(f"legacy view inc-{n} does not compile: {'; '.join(base.messages)}")
        views.append(view)
        bases[n] = base
    types = store.get_config(pid, "rfi_types") or {}
    decisions: dict[str, list[ViewDecision]] = {}
    fresh = stale = 0
    for n in INCS:
        rows = []
        for rid, d in store.get_decisions(pid, n).items():
            stored = store.get_rfi(pid, rid)
            is_fresh = stored is not None and legacy_signature_fresh(
                stored.data, d.signature, types, inc)
            sig = bases[n].signature(stored.data) if is_fresh else None
            fresh, stale = fresh + is_fresh, stale + (not is_fresh)
            rows.append(ViewDecision(rid, f"inc-{n}", d.decision, sig, d.version, d.decided_at,
                                     d.decided_by))
        decisions[f"inc-{n}"] = rows
    return {"tagSets": [LEGACY_TAG_SET], "scope": {KIND: legacy_scope()},
            "received": legacy_received(), "views": views, "decisions": decisions,
            "visits": {f"INC {n}": f"inc-{n}" for n in INCS},
            "fresh": fresh, "stale": stale}


def _put(store, pid: str, key: str, value, by: str) -> None:
    store.put_settings_doc(pid, key, value, store.get_settings_doc(pid, key)["version"], by)


def migrate_legacy(store, pid: str, *, dry_run: bool = False, replace: bool = False,
                   by: str = BY) -> dict:
    """Write UCSF's legacy rules as condition data (never the mode). Unknown project ->
    KeyError; any view present and not `replace` -> ValueError("views_exist"); `replace`
    outside legacy mode -> ValueError("mode_not_legacy"); no single field named "Increment"
    in the project's catalog -> ValueError (the rules need its key, found by name).

    Run it while no one is deciding: the decisions are read into the plan first and written
    after, so a decision made in between is not copied (prove reports it). A run that stopped
    part way (or missed a decision) is recovered by running again with `replace` while the
    project is still in legacy mode; legacy decisions and visits are only read, never
    changed."""
    _need_project(store, pid)
    existing = store.list_views(pid, KIND, None)
    if existing and not replace:
        raise ValueError("views_exist")
    mode = store.get_project(pid).get("conditions_mode") or "legacy"
    if replace and existing and mode != "legacy":
        raise ValueError("mode_not_legacy")
    plan = _plan(store, pid)
    counts = {"tagSets": len(plan["tagSets"]), "views": len(plan["views"]),
              "decisions": sum(len(r) for r in plan["decisions"].values()),
              "freshDecisions": plan["fresh"], "staleDecisions": plan["stale"], "visits": 0}
    if dry_run:
        shown = {**plan, "decisions": {v: [dataclasses.asdict(r) for r in rows]
                                       for v, rows in plan["decisions"].items()}}
        for k in ("fresh", "stale"):
            shown.pop(k)
        return {**counts, "dryRun": True, "plan": json.loads(json.dumps(shown, default=str))}
    legacy_ids = {f"inc-{n}" for n in INCS}
    replaced: set[str] = set()
    for view in existing:
        if view["id"] in legacy_ids:
            store.delete_view(pid, view["id"], view["version"], by)
            store.replace_view_decisions(pid, view["id"], [])
            replaced.add(view["id"])
    _put(store, pid, "tag_sets:rfi", plan["tagSets"], by)
    _put(store, pid, "scope", plan["scope"], by)
    _put(store, pid, "received:rfi", plan["received"], by)
    for n, view in zip(INCS, plan["views"]):
        store.create_view(pid, KIND, view, by)
        rows = plan["decisions"][view["id"]]
        store.replace_view_decisions(pid, view["id"], rows)
        # one audit row per bulk copy (the decision rows themselves are not audited one by one)
        store.add_audit(pid, by, "view_decisions_copied",
                        {"from": f"INC {n}", "to": view["id"], "count": len(rows),
                         "replaced": view["id"] in replaced})
    counts["visits"] = store.copy_visits(pid, plan["visits"])
    return {**counts, "dryRun": False}


# ---------------------------------------------------------------- received-check

def _number(store, pid: str, rid: str) -> str:
    row = store.get_rfi(pid, rid)
    return str((row.data.get("customIdentifier") if row else None) or "").strip()


def _data_name(data: dict | None) -> str:
    """"RFI <number>" of a stored RFI's data, or neutral text without a number (never its id)."""
    number = str((data or {}).get("customIdentifier") or "").strip()
    return f"RFI {number}" if number else "RFI (no number)"


def _name(store, pid: str, rid: str) -> str:
    """"RFI <number>", or neutral text when the RFI has no number (never its id)."""
    row = store.get_rfi(pid, rid)
    return _data_name(row.data if row else None)


def received_check(store, pid: str, *, live_client=None, sample: int = 300,
                   seed: int = 0) -> list[str]:
    """Differences between the legacy "received by" date and the condition engine's, one line
    per RFI (named by number). DB mode: every RFI with stored activity entries, the stored date
    vs the engine on the stored (trimmed) entries. `live_client`: the full activity logs of all
    in-scope RFIs plus `sample` random others are read (read-only) and both rules run on them.
    A definition that does not compile -> one line saying so. Unknown project -> KeyError."""
    _need_project(store, pid)
    ctx = cp.context(store, pid)
    compiled = history.compile_received(cp.received_definition(store, pid), ctx)
    if isinstance(compiled, CompileError):
        return [f"received definition does not compile: {'; '.join(compiled.messages)}"]
    user = ctx.connection_user_id
    lines: list[str] = []
    failed: set[str] = set()
    if live_client is None:
        entries = store.received_backlog(pid, "", 2 ** 31 - 1)  # "" matches no stored hash
        stored = store.get_rfi_derived(pid, list(entries))
        pairs = {rid: ((stored.get(rid) or {}).get("receivedAt"),
                       history.received_at(trim_activity(e), compiled))
                 for rid, e in entries.items()}
    else:
        scope = store.scope_ids(pid)
        others = sorted(store.all_ids(pid) - scope)
        picked = random.Random(seed).sample(others, min(max(sample, 0), len(others)))
        pairs = {}
        for rid in sorted(scope) + picked:
            try:
                full = live_client.rfi_activities(rid)
            except Exception:  # noqa: BLE001 - one unreadable RFI is a difference, not a crash
                failed.add(rid)
                continue
            pairs[rid] = (activity.received_at(full, user), history.received_at(full, compiled))
    found = {rid: f"{_name(store, pid, rid)}: legacy {old} but conditions {new}"
             for rid, (old, new) in pairs.items() if old != new}
    found.update({rid: f"{_name(store, pid, rid)}: could not read activity history"
                  for rid in failed})
    for rid in sorted(found, key=lambda r: (_number(store, pid, r), r)):
        lines.append(found[rid])
    return lines


# ---------------------------------------------------------------- rules (R7)

class RulesRefused(ValueError):
    """A rules file or project state the switch refuses (exit 2)."""


def rules_doc(store, pid: str) -> dict:
    """The project's current rules: the stored scope document (the effective one when none is
    stored), the effective received definition, and both documents' versions."""
    _need_project(store, pid)
    scope = store.get_settings_doc(pid, "scope")
    received = store.get_settings_doc(pid, "received:rfi")
    value = scope["value"]
    if not (isinstance(value, dict) and isinstance(value.get(KIND), dict)):
        value = {KIND: cp.scope_condition(store.get_project(pid))}
    return {"scope": value, "received:rfi": cp.received_definition(store, pid),
            "versions": {"scope": scope["version"], "received:rfi": received["version"]}}


def rules_template() -> dict:
    """The default rules: no extra scope condition, received = NYA assignee or co-reviewer."""
    return {"scope": {KIND: copy.deepcopy(cp.NYA_SCOPE)},
            "received:rfi": copy.deepcopy(DEFAULT_RECEIVED)}


def _full(cond):
    if isinstance(cond, dict) and ("root" in cond or "v" in cond or "kind" in cond):
        return cond
    return {"v": CONDITION_VERSION, "kind": KIND, "root": cond}


def check_rules(store, pid: str, doc) -> dict:
    """The rules file's `{"scope", "received:rfi"}` normalised as the settings API stores
    them; RulesRefused (plain-language reason) when either is missing or does not compile."""
    if not isinstance(doc, dict) or not all(k in doc for k in RULES_KEYS):
        raise RulesRefused('the rules file needs both "scope" and "received:rfi"')
    ctx = cp.context(store, pid)
    scope = doc["scope"]
    cond = scope.get(KIND) if isinstance(scope, dict) and KIND in scope else scope
    if not isinstance(cond, dict):
        raise RulesRefused("the scope must be a condition")
    cond = _full(cond)
    compiled = compile_condition(cond, ctx)
    if isinstance(compiled, CompileError):
        raise RulesRefused("scope: " + "; ".join(compiled.messages))
    if RECEIVED_KEY in compiled.reads:
        raise RulesRefused("scope: " + cp.SCOPE_NO_RECEIVED)
    if compiled.time_dependent:
        raise RulesRefused("scope: " + cp.SCOPE_NOT_TIMED)
    received = copy.deepcopy(doc["received:rfi"])
    messages = check_received_definition(received, ctx)
    if messages:
        raise RulesRefused("received:rfi: " + "; ".join(messages))
    return {"scope": {KIND: cond},
            "received:rfi": {**received, "condition": _full(received["condition"])}}


def _diff(current: dict, new: dict) -> dict:
    return {k: {"changed": current[k] != new[k], "from": current[k], "to": new[k]}
            for k in RULES_KEYS}


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8")


def switch_rules(store, pid: str, doc, *, confirm: bool = False, by: str = RULES_BY,
                 backup: str | None = None, sleep=time.sleep) -> tuple[int, dict]:
    """(exit code, output). Without `confirm`: the difference only, nothing written. With it,
    under the project's sync lock (waiting up to RULES_LOCK_WAIT; never free -> exit 1,
    nothing written): back up the current rules, write scope then received (audited, `by`),
    `apply_rules` uncapped, release. RulesRefused: mode not `conditions`, invalid file."""
    from backend.sync import waiting_sync_lock

    _need_project(store, pid)
    mode = store.get_project(pid).get("conditions_mode") or "legacy"
    if mode != "conditions":
        raise RulesRefused(f"the project is in {mode} mode; a rules switch needs conditions "
                           "mode")
    new = check_rules(store, pid, doc)
    current = rules_doc(store, pid)
    out = {"projectId": pid, "diff": _diff(current, new)}
    if not confirm:
        return 0, {**out, "changed": False, "note": "not changed; add --confirm to switch"}
    with waiting_sync_lock(store, pid, sleep, RULES_LOCK_WAIT, RULES_LOCK_RETRY) as held:
        if held is None:
            return 1, {**out, "changed": False, "error": "sync_running",
                       "note": "a sync held the lock the whole time; run it again"}
        current = rules_doc(store, pid)  # re-read under the lock
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = Path(backup or f"backups/rules-{pid}-{stamp}.json")
        _write_json(path, current)
        for key in RULES_KEYS:
            store.put_settings_doc(pid, key, new[key],
                                   store.get_settings_doc(pid, key)["version"], by)
        counts = cp.apply_rules(store, pid, rederive_limit=None)
    return 0, {**out, "diff": _diff(current, new), "changed": True, "backup": str(path),
               "counts": counts}


# ---------------------------------------------------------------- inc-rule

INC_RULE_BY = "conditions_cli inc-rule"


class IncRuleRefused(ValueError):
    """An INC view's stored rule is neither the previous nor the current one (exit 2)."""


def _inc_views(store, pid: str) -> dict[int, dict]:
    views = {v["id"]: v for v in store.list_all_views(pid, KIND)}
    return {n: views[f"inc-{n}"] for n in INCS if f"inc-{n}" in views}


def _rule_state(view: dict, n: int, inc_key: str) -> str:
    base = view.get("base_filter")
    if base == legacy_base_filter(n, inc_key):
        return "current"
    if base == legacy_base_filter_v1(n, inc_key):
        return "previous"
    return "customised"


def _inc_moves(store, pid: str, n: int, view: dict, ctx, rows, inc_key: str) -> dict:
    """RFIs the new INC n rule places in another base bucket than the stored one, among the
    rows the views draw from that the view's filter keeps and no decision places (a decision
    applies first, so a decided RFI does not move). Named by number, never by id."""
    old = compile_base(view["base_filter"], ctx)
    new = compile_base(legacy_base_filter(n, inc_key), ctx)
    if isinstance(old, CompileError) or isinstance(new, CompileError):
        raise IncRuleRefused(f"INC {n}: the rule does not compile")
    flt = view.get("filter")
    flt = compile_condition(flt, ctx) if isinstance(flt, dict) else None
    keep = flt.matches if flt is not None and not isinstance(flt, CompileError) else None
    decided = {rid for rid, d in store.get_view_decisions(pid, view["id"]).items()
               if d.decision is not None}
    moves: dict[str, list[str]] = {}
    held: list[str] = []
    for row in rows:
        data = row.data
        if keep is not None and not keep(data):
            continue
        a, b = old.bucket(data), new.bucket(data)
        if a == b:
            continue
        rid = data.get("id")
        name = _data_name(data)  # from the row already read: no round trip per RFI
        if rid in decided:
            held.append(name)
            continue
        moves.setdefault(f"{a or 'not listed'} -> {b or 'not listed'}", []).append(name)
    return {"moves": {k: sorted(v) for k, v in sorted(moves.items())},
            "decidedUnchanged": sorted(held)}


def inc_rule(store, pid: str, *, confirm: bool = False, by: str = INC_RULE_BY
             ) -> tuple[int, dict]:
    """Bring the stored INC views (`inc-1`..`inc-6`, written by `migrate-legacy`) to the
    current increment rule ("a doubt only on a mismatch": e.g. a title INC tag that is one of
    the Increment field's values includes the RFI in every increment the field lists).
    Without `confirm` nothing is written: per view its rule (current / previous) and the RFIs
    moving bucket (expected: only `review -> include`). With it, each view still on the
    previous rule is updated in ONE transaction (`update_views`: versioned, audited
    `view_updated` each); a view changed meanwhile (StaleView) -> exit 1 with nothing
    written (no view half-migrated), run again. Idempotent: a second run finds every
    view current. Refused (IncRuleRefused, exit 2, nothing written): a view whose rule was
    edited by hand (neither the previous nor the current rule), or no single field named
    "Increment" in the project's catalog (its key is found by name). Unknown project ->
    KeyError."""
    from backend.errors import StaleView

    _need_project(store, pid)
    views = _inc_views(store, pid)
    out: dict = {"projectId": pid, "views": {}}
    if not views:
        return 0, {**out, "changed": False,
                   "note": "no INC views; legacy mode already uses the rule in code"}
    ctx = cp.context(store, pid)
    inc = increment_field(ctx.catalog)
    if inc.key is None:
        raise IncRuleRefused(NamedField(INCREMENT, None, inc.problem).describe())
    custom = [f"INC {n}" for n, v in views.items()
              if _rule_state(v, n, inc.key) == "customised"]
    if custom:
        raise IncRuleRefused(f"{', '.join(custom)}: the stored rule was edited by hand; "
                             "not changed (update it in the app or rebuild it)")
    rows = store.view_rows(pid, None)
    due = [n for n, v in views.items() if _rule_state(v, n, inc.key) == "previous"]
    total = 0
    for n, view in views.items():
        entry: dict = {"rule": _rule_state(view, n, inc.key)}
        if n in due:
            entry.update(_inc_moves(store, pid, n, view, ctx, rows, inc.key))
            entry["reviewToIncluded"] = len(entry["moves"].get("review -> include", []))
            total += entry["reviewToIncluded"]
        out["views"][f"INC {n}"] = entry
    out["missing"] = [f"INC {n}" for n in INCS if n not in views]
    out["reviewToIncluded"] = total
    if not confirm:
        note = ("nothing to change" if not due
                else "not changed; add --confirm to update the views")
        return 0, {**out, "changed": False, "note": note}
    if not due:
        return 0, {**out, "changed": False}
    try:  # one transaction: every due view or none
        store.update_views(pid, [(f"inc-{n}", {"base_filter": legacy_base_filter(n, inc.key)},
                                  views[n]["version"]) for n in due], by)
    except StaleView as e:
        vid = str(e.view.get("id") or "")
        which = f"INC {vid[4:]}" if vid.startswith("inc-") else "a view"
        return 1, {**out, "changed": False, "error": "view_changed",
                   "note": f"{which} changed meanwhile; nothing written; run it again"}
    for n in due:
        out["views"][f"INC {n}"]["updated"] = True
    return 0, {**out, "changed": True}


# ---------------------------------------------------------------- add-columns

ADD_COLUMNS_BY = "conditions_cli add-columns"
# The locked NYA date columns (frontend `REQUIRED_COLUMN_KEYS`), placed after the RFI#,
# Title and Question columns, in this order.
NYA_DATE_COLUMNS = (("receivedByNyaAt", "Received by NYA"),
                    ("respondedByNyaAt", "Responded by NYA"))
_ANCHOR_KEYS = ("customIdentifier", "title", "question")


def _with_nya_columns(columns) -> tuple[list[dict], list[str]]:
    """The view's columns with every NYA date column listed and shown: a missing one is
    inserted after the last of RFI# / Title / Question (else first), each after the one
    before it; one saved hidden is switched on. Returns (columns, what changed)."""
    from backend.store import normalize_view_columns

    cols = normalize_view_columns(columns)
    changed: list[str] = []
    for key, label in NYA_DATE_COLUMNS:
        at = next((i for i, c in enumerate(cols) if c["key"] == key), None)
        if at is not None:
            if not cols[at]["enabled"]:
                cols[at] = {**cols[at], "enabled": True}
                changed.append(f"shown: {label}")
            continue
        before = {n for n, _ in NYA_DATE_COLUMNS[:[n for n, _ in NYA_DATE_COLUMNS].index(key)]}
        anchors = [i for i, c in enumerate(cols)
                   if c["key"] in _ANCHOR_KEYS or c["key"] in before]
        pos = max(anchors) + 1 if anchors else 0
        cols.insert(pos, {"key": key, "label": label, "type": "datetime", "enabled": True})
        changed.append(f"added: {label}")
    for i, c in enumerate(cols, start=1):
        c["order"] = i
    return cols, changed


def add_columns(store, pid: str, *, confirm: bool = False, by: str = ADD_COLUMNS_BY
                ) -> tuple[int, dict]:
    """List "Received by NYA" and "Responded by NYA" (shown) in every saved view of the
    project, shared and private. Without `confirm` nothing is written: per view what would
    change. With it, all due views in ONE transaction (`update_views`: versioned; shared ones
    audited `view_updated`); a view changed meanwhile -> exit 1, nothing written, run again.
    Idempotent. Legacy increment configs (legacy mode) are not changed. Unknown project ->
    KeyError."""
    from backend.errors import StaleView

    _need_project(store, pid)
    views = store.list_all_views(pid, "rfi")
    out: dict = {"projectId": pid, "views": {}}
    due: list[tuple[str, dict, int]] = []
    for v in views:
        cols, changed = _with_nya_columns(v.get("columns"))
        out["views"][f"{v.get('name')} ({v['id']}, {v.get('visibility')})"] = changed or "current"
        if changed:
            due.append((v["id"], {"columns": cols}, v["version"]))
    out["due"] = len(due)
    if not views:
        return 0, {**out, "changed": False, "note": "no saved views"}
    if not confirm or not due:
        note = ("nothing to change" if not due
                else "not changed; add --confirm to update the views")
        return 0, {**out, "changed": False, "note": note}
    try:
        store.update_views(pid, due, by)
    except StaleView:
        return 1, {**out, "changed": False, "error": "view_changed",
                   "note": "a view changed meanwhile; nothing written; run it again"}
    return 0, {**out, "changed": True}


# ---------------------------------------------------------------- CLI

def _rules_cmd(store, args) -> tuple[int, dict]:
    if args.action == "save":
        path = Path(args.out)
        _write_json(path, rules_doc(store, args.project))
        return 0, {"projectId": args.project, "out": str(path)}
    if args.action == "template":
        path = Path(args.out)
        _write_json(path, rules_template())
        return 0, {"projectId": args.project, "out": str(path)}
    try:
        doc = json.loads(Path(args.source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RulesRefused(f"the rules file could not be read: {e}") from None
    return switch_rules(store, args.project, doc, confirm=args.confirm, by=args.by,
                        backup=args.backup)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.conditions_cli",
        description="UCSF condition-builder migration: rules as data, received check, mode.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mig = sub.add_parser(
        "migrate-legacy", help="write today's rules as tag set/scope/views (never the mode)",
        description="Write today's rules as tag set, scope, received definition and views "
                    "inc-1..inc-6 with their decisions; never changes the mode. Run while no "
                    "one is deciding: a decision made during the run is not copied (rerun with "
                    "--replace in legacy mode to recover). Exit 2: unknown project or refused.")
    mig.add_argument("--project", required=True, help="the project id")
    mig.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    mig.add_argument("--replace", action="store_true",
                     help="delete views inc-1..inc-6 and their decisions first "
                          "(legacy mode only)")
    mig.add_argument("--out", help="summary JSON file (default backups/conditions-<id>.json)")
    chk = sub.add_parser("received-check", help="compare stored received dates with the rule")
    chk.add_argument("--project", required=True, help="the project id")
    chk.add_argument("--live", action="store_true", help="also read ACC activity logs (read-only)")
    chk.add_argument("--sample", type=int, default=300, help="live: random RFIs outside scope")
    mode = sub.add_parser("mode", help="show or switch the conditions mode")
    mode.add_argument("--project", required=True, help="the project id")
    mode.add_argument("mode", choices=CONDITIONS_MODES)
    mode.add_argument("--confirm", action="store_true", help="really change the mode")
    rules = sub.add_parser(
        "rules", help="save / template / switch the scope and received rule (DB only)",
        description="Save the current scope and received rule, write the default template, or "
                    "switch to a rules file under the sync lock (dry run without --confirm). "
                    "Exit 1: the sync lock never came free. Exit 2: unknown project, not in "
                    "conditions mode, or invalid file.")
    rules.add_argument("--project", required=True, help="the project id")
    racts = rules.add_subparsers(dest="action", required=True)
    rsave = racts.add_parser("save", help="write the current rules to a file")
    rsave.add_argument("--out", required=True, help="output JSON file")
    rtpl = racts.add_parser("template", help="write the default rules to a file")
    rtpl.add_argument("--out", required=True, help="output JSON file")
    rsw = racts.add_parser("switch", help="switch to the rules in a file")
    rsw.add_argument("--from", dest="source", required=True, help="rules JSON file")
    rsw.add_argument("--confirm", action="store_true", help="really switch")
    rsw.add_argument("--by", default=RULES_BY, help="audit name (e.g. your upn)")
    rsw.add_argument("--backup", help="backup of the current rules "
                                      "(default backups/rules-<id>-<UTC stamp>.json)")
    inc = sub.add_parser(
        "inc-rule", help="bring the INC views to the current increment rule (DB only)",
        description="Show (default) or, with --confirm, write the current increment rule "
                    "(a doubt only on a mismatch) into views inc-1..inc-6 still on the previous "
                    "rule; prints per view the RFIs that move (review -> include). Idempotent, "
                    "audited. Exit 1: a view changed meanwhile (run again). Exit 2: unknown "
                    "project or a view whose rule was edited by hand.")
    inc.add_argument("--project", required=True, help="the project id")
    inc.add_argument("--confirm", action="store_true", help="really update the views")
    inc.add_argument("--by", default=INC_RULE_BY, help="audit name (e.g. your upn)")
    addc = sub.add_parser(
        "add-columns", help="list Received by NYA + Responded by NYA in every saved view",
        description="Show (default) or, with --confirm, add the locked NYA date columns "
                    "(Received by NYA, Responded by NYA) to every saved view, shared and "
                    "private (one saved hidden is shown). Idempotent; shared views audited. "
                    "Exit 1: a view changed meanwhile (run again). Exit 2: unknown project.")
    addc.add_argument("--project", required=True, help="the project id")
    addc.add_argument("--confirm", action="store_true", help="really update the views")
    addc.add_argument("--by", default=ADD_COLUMNS_BY, help="audit name (e.g. your upn)")
    args = parser.parse_args(argv)

    pool = None
    code = 0
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        if args.cmd == "migrate-legacy":
            out = {"projectId": args.project,
                   **migrate_legacy(store, args.project, dry_run=args.dry_run,
                                    replace=args.replace)}
            if not args.dry_run:
                path = Path(args.out or f"backups/conditions-{args.project}.json")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str),
                                encoding="utf-8")
                out["out"] = str(path)
        elif args.cmd == "inc-rule":
            code, out = inc_rule(store, args.project, confirm=args.confirm, by=args.by)
        elif args.cmd == "add-columns":
            code, out = add_columns(store, args.project, confirm=args.confirm, by=args.by)
        elif args.cmd == "rules":
            code, out = _rules_cmd(store, args)
        elif args.cmd == "received-check":
            client = _client_for(store, args.project) if args.live else None
            lines = received_check(store, args.project, live_client=client, sample=args.sample)
            out = {"projectId": args.project, "differences": len(lines), "lines": lines}
            code = 1 if lines else 0
        else:
            project = store.get_project(args.project)
            out = {"projectId": args.project, "mode": project.get("conditions_mode"),
                   "shadow": store.get_shadow(args.project)}
            if args.confirm:
                store.set_conditions_mode(args.project, args.mode, "conditions_cli")
                out["mode"] = args.mode
                out["changed"] = True
            else:
                out["changed"] = False
                out["note"] = f"not changed; add --confirm to set {args.mode}"
    except (RulesRefused, IncRuleRefused) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        msg = {"mode_not_legacy": "--replace only works while the project is in legacy mode "
                                  "(switch it back with the mode command first)",
               "views_exist": "views already exist; use --replace to rebuild them"
               }.get(str(e), str(e))
        print(f"refused: {msg}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
