"""Condition builder CLIs: check received dates, save / switch the rules, add the NYA columns.

CLI (run from the repo root):
  python -m backend.conditions_cli received-check --project <id> [--live] [--sample 300]
  python -m backend.conditions_cli rules --project <id> save --out <file>
  python -m backend.conditions_cli rules --project <id> template --out <file>
  python -m backend.conditions_cli rules --project <id> switch --from <file> [--confirm]
      [--by <upn>] [--backup backups/rules-<id>-<UTC stamp>.json]
  python -m backend.conditions_cli add-columns --project <id> [--confirm] [--by <upn>]
  python -m backend.conditions_cli add-due-columns --project <id> [--confirm] [--by <upn>]
  python -m backend.conditions_cli seed-submittal-views --project <id> [--confirm] [--by <upn>]

The legacy migration commands (`migrate-legacy`, `mode`, `inc-rule`) are retired with the
legacy mode; a project row still on a retired mode is fixed with
`python -m backend.projects_cli set-conditions-mode --project <id>`.

`received-check` compares the stored v1 "received by" date with the condition engine's (DB
only; `--live` also reads activity logs from ACC, read-only); exit 0 = no differences, 1
otherwise. Unknown project -> exit 2.

`rules` (R7, DB only): `save` writes the project's scope document and effective received
definition (with their versions) to `--out`; `template` writes the default rules (empty scope,
assignee-or-co-reviewer received rule). `switch --from <file>` prints the difference and writes
nothing unless `--confirm`; with it, it takes the project's sync lock (waits up to 30 min; never
free -> exit 1, nothing written), saves the current rules to `--backup`, writes the scope then
the received definition (audited, `--by`), applies them (re-derive every received date,
regroup, rescope) and prints the counts. Rollback = `switch --from <backup> --confirm` (NYA
marks stay). Refused (exit 2): unknown project, mode not `conditions`, invalid file.

`presets adopt|expand` (DB only; edit-views plan, Task 4): `adopt` stores every view whose rule
is exactly a setup-built increment rule as its label preset (`presets.match_label`; hand-edited
rules stay), `expand` writes presets back as condition data byte-identical to before (rollback
before an older build). Dry run without `--confirm`; with it under the project's sync lock, all
in one `update_views` (versioned) + one audit. Exit 1: lock never free, a view changed meanwhile,
a preset that can't be expanded. Exit 2: unknown project.

`seed-submittal-views` (DB only; submittals switched on or not): copies the RFI `inc` tag set
to the submittal tag sets when they lack it, and creates one shared submittal view `sub-inc-N`
per RFI view `inc-N` (same name, the submittal increment rule of
`presets.submittal_increment_base_filter`), plus "All submittals" when no submittal view has
that name, all in ONE `create_views_atomic` call (all or nothing). Without `--confirm` it only
prints what it would create. Idempotent (existing ids / the preset are skipped). Exit 2:
unknown project or no `inc` tag set.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from backend import activity
from backend.conditions import history
from backend.conditions import project as cp
from backend.conditions.engine import compile as compile_condition
from backend.conditions.fields import RECEIVED_KEY
from backend.conditions.history import DEFAULT_RECEIVED, check_received_definition
from backend.conditions.model import CONDITION_VERSION, CompileError
from backend.history import trim_activity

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


# ---------------------------------------------------------------- add-due-columns

ADD_DUE_COLUMNS_BY = "conditions_cli add-due-columns"
# The two due dates per kind, in this order: ours ("NYA due (calculated)") then ACC's.
DUE_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "rfi": (("nyaReviewDue", "NYA due (calculated)"), ("dueDate", "Due (ACC)")),
    "submittal": (("nyaReviewDue", "NYA due (calculated)"), ("nyaDueDate", "Due (ACC)")),
}
_DUE_ANCHOR = "receivedByNyaAt"


def _with_due_columns(columns, kind: str) -> tuple[list[dict], list[str]]:
    """The view's columns with both due dates of `kind` listed and shown: a missing one is
    inserted after "Received by NYA" (else after the last column), each after the one before
    it; one saved hidden is switched on. A saved label that is a retired default name
    (`presets.RETIRED_LABELS`, e.g. "Due (per ACC)") becomes the current one; a typed label
    stays. Returns (columns, what changed)."""
    from backend.conditions.presets import current_label
    from backend.store import normalize_view_columns

    cols = normalize_view_columns(columns)
    changed: list[str] = []
    for i, c in enumerate(cols):
        new = current_label(kind, c["key"], c.get("label"))
        if new is not None:
            changed.append(f"renamed: {c['label'].strip()} -> {new}")
            cols[i] = {**c, "label": new}
    pair = DUE_COLUMNS[kind]
    for n, (key, label) in enumerate(pair):
        at = next((i for i, c in enumerate(cols) if c["key"] == key), None)
        if at is not None:
            if not cols[at]["enabled"]:
                cols[at] = {**cols[at], "enabled": True}
                changed.append(f"shown: {label}")
            continue
        anchors = {_DUE_ANCHOR, *(k for k, _ in pair[:n])}
        after = [i for i, c in enumerate(cols) if c["key"] in anchors]
        pos = max(after) + 1 if after else len(cols)
        cols.insert(pos, {"key": key, "label": label, "type": "date", "enabled": True})
        changed.append(f"added: {label}")
    for i, c in enumerate(cols, start=1):
        c["order"] = i
    return cols, changed


def add_due_columns(store, pid: str, *, confirm: bool = False, by: str = ADD_DUE_COLUMNS_BY
                    ) -> tuple[int, dict]:
    """List both due dates ("NYA due (calculated)" and "Due (ACC)", shown, after "Received
    by NYA") in every saved RFI and submittal view of the project, shared and private. As
    `add_columns`: without `confirm` nothing is written (per view what would change); with
    it, all due views in ONE transaction (`update_views`); a view changed meanwhile -> exit
    1, nothing written. Idempotent. Unknown project -> KeyError."""
    from backend.errors import StaleView

    _need_project(store, pid)
    out: dict = {"projectId": pid, "views": {}}
    due: list[tuple[str, dict, int]] = []
    seen = 0
    for kind in DUE_COLUMNS:
        for v in store.list_all_views(pid, kind):
            seen += 1
            cols, changed = _with_due_columns(v.get("columns"), kind)
            out["views"][f"{kind}: {_view_label(v)}"] = changed or "current"
            if changed:
                due.append((v["id"], {"columns": cols}, v["version"]))
    out["due"] = len(due)
    if not seen:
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


# ---------------------------------------------------------------- seed-submittal-views

SEED_BY = "conditions_cli"
INC_TAG_SET = "inc"
_RFI_INC_VIEW = re.compile(r"^inc-(\d+)$")


def _tag_set(value, tag_id: str) -> dict | None:
    return next((t for t in value or () if isinstance(t, dict) and t.get("id") == tag_id),
                None)


def seed_submittal_views(store, pid: str, *, confirm: bool = False, by: str = SEED_BY
                         ) -> tuple[int, dict]:
    """See the module doc. Returns (exit code, summary). Unknown project -> KeyError; no
    `inc` tag set (RFI or submittal) -> RulesRefused."""
    from backend import submittal_fields
    from backend.conditions import presets

    _need_project(store, pid)
    rfi_tags = store.get_settings_doc(pid, "tag_sets:rfi")
    sub_tags = store.get_settings_doc(pid, "tag_sets:submittal")
    tag_set = _tag_set(sub_tags["value"], INC_TAG_SET)
    copy_tags = tag_set is None
    if copy_tags:
        tag_set = _tag_set(rfi_tags["value"], INC_TAG_SET)
    if tag_set is None:
        raise RulesRefused("the project has no 'inc' tag set")
    columns = submittal_fields.default_columns()
    existing = store.list_all_views(pid, "submittal")
    taken_ids = {v["id"] for v in existing}
    rfi_inc = []
    for v in store.list_all_views(pid, "rfi"):
        m = _RFI_INC_VIEW.match(v["id"])
        if m and v.get("visibility") == "shared":
            rfi_inc.append((int(m.group(1)), v))
    views: list[dict] = []
    skipped: list[str] = []
    for n, v in sorted(rfi_inc, key=lambda x: x[0]):
        new_id = presets.SUBMITTAL_VIEW_PREFIX + v["id"]
        if new_id in taken_ids or store.get_view_def(pid, new_id) is not None:
            skipped.append(new_id)
            continue
        try:
            views.append(presets.submittal_increment_view(v, n, tag_set, columns))
        except ValueError as e:  # n outside the tag set: named, never a silent skip
            skipped.append(f"{new_id} ({e})")
    has_all = any(str(v.get("name") or "").casefold() == presets.ALL_SUBMITTALS.casefold()
                  for v in existing)
    if not has_all:
        views.append(presets.all_submittals_view(columns, position=len(existing) + len(views)))
    out = {"projectId": pid, "copyTagSet": copy_tags,
           "create": [f"{v['name']} ({v['id']})" for v in views], "skipped": skipped}
    if not confirm or (not views and not copy_tags):
        note = ("nothing to create" if not views and not copy_tags
                else "not created; add --confirm to create them")
        return 0, {**out, "changed": False, "note": note}
    if copy_tags:
        value = [t for t in sub_tags["value"] or () if isinstance(t, dict)] + [
            copy.deepcopy(tag_set)]
        store.put_settings_doc(pid, "tag_sets:submittal", value, sub_tags["version"], by)
    if views:
        store.create_views_atomic(pid, "submittal", views, by, require_no_shared=False)
    return 0, {**out, "changed": True}


# ---------------------------------------------------------------- presets (edit-views Task 4)

PRESETS_BY = "conditions_cli presets"
PRESET_KINDS = ("rfi", "submittal")


def _view_label(v: dict) -> str:
    return f"{v.get('name')} ({v['id']}, {v.get('visibility')})"


def _preset_plan(store, pid: str, action: str) -> tuple[dict, list, list]:
    """Per view what `action` would do, the due updates [(id, {"base_filter": ...}, version)]
    and the views that can't be expanded. `adopt`: a setup-built rule (exact match,
    `presets.match_label`) -> its label rule; anything else stays as it is. `expand`: a label
    rule -> its condition data (`presets.expand_label`, byte-identical to the builders)."""
    from backend.conditions import presets
    from backend.conditions.engine import _label_field_key
    from backend.named_fields import increment_field

    views: dict = {}
    due: list = []
    failed: list = []
    for kind in PRESET_KINDS:
        ctx = cp.context(store, pid, kind=kind, only_for=())
        tag_sets = store.get_settings_doc(pid, f"tag_sets:{kind}")["value"] or []
        key = increment_field(ctx.catalog).key if kind == KIND else None
        for v in store.list_all_views(pid, kind):
            base = v.get("base_filter")
            name = _view_label(v)
            if not base:
                views[name] = "no rule (lists every item in scope)"
                continue
            if action == "adopt":
                if presets.is_label_rule(base):
                    views[name] = "already a preset"
                    continue
                rule = presets.match_label(base, tag_sets, key, kind)
                if rule is None:
                    views[name] = "stays custom (edited by hand)"
                    continue
                new = rule
            else:
                if not presets.is_label_rule(base):
                    views[name] = "custom conditions (nothing to expand)"
                    continue
                try:
                    rule = presets.LabelRule.from_json(base)
                    new = presets.expand_label(rule, ctx, _label_field_key(rule, ctx))
                except presets.LabelRuleError as e:
                    views[name] = f"can't expand: {e.message}"
                    failed.append(name)
                    continue
            try:
                words = presets.describe_label(rule, ctx)
            except presets.LabelRuleError:
                words = json.dumps(rule if action == "adopt" else base)
            views[name] = f"-> preset: {words}" if action == "adopt" else \
                f"-> custom conditions (from the preset: {words})"
            due.append((v["id"], {"base_filter": new}, v["version"]))
    return views, due, failed


def presets_cmd(store, pid: str, action: str, *, confirm: bool = False, by: str = PRESETS_BY,
                sleep=time.sleep) -> tuple[int, dict]:
    """`adopt`: store the setup-built view rules as label presets; `expand`: write presets
    back as today's condition data (the rollback before an older build). Without `confirm`
    nothing is written: per view what would change. With it, under the project's sync lock
    (as the settings routes; waits up to RULES_LOCK_WAIT, never free -> exit 1, nothing
    written), re-planned under the lock, all due views in ONE `update_views` (versioned, shared
    ones audited `view_updated`) plus one `view_rules_to_presets` / `view_rules_expanded`
    audit. A view changed meanwhile -> exit 1, nothing written. A preset that can't be
    expanded -> exit 1 (the others are still written). Unknown project -> KeyError."""
    from backend.errors import StaleView
    from backend.sync import waiting_sync_lock

    _need_project(store, pid)
    views, due, failed = _preset_plan(store, pid, action)
    out: dict = {"projectId": pid, "action": action, "views": views, "due": len(due)}
    if failed:
        out["failed"] = failed
    code = 1 if failed else 0
    if not confirm or not due:
        note = ("nothing to change" if not due
                else f"not changed; add --confirm to {action} the views")
        return code, {**out, "changed": False, "note": note}
    with waiting_sync_lock(store, pid, sleep, RULES_LOCK_WAIT, RULES_LOCK_RETRY) as held:
        if held is None:
            return 1, {**out, "changed": False, "error": "sync_running",
                       "note": "a sync held the lock the whole time; run it again"}
        views, due, failed = _preset_plan(store, pid, action)  # re-read under the lock
        out.update(views=views, due=len(due))
        if not due:
            return code, {**out, "changed": False, "note": "nothing to change"}
        try:
            store.update_views(pid, due, by)
        except StaleView:
            return 1, {**out, "changed": False, "error": "view_changed",
                       "note": "a view changed meanwhile; nothing written; run it again"}
        store.add_audit(pid, by, "view_rules_to_presets" if action == "adopt"
                        else "view_rules_expanded",
                        {"count": len(due), "views": [vid for vid, _c, _v in due]})
    return code, {**out, "changed": True}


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


def nya_parties_cmd(store, pid: str, action: str, *, out: str | None = None,
                    src: str | None = None, confirm: bool = False, by: str = RULES_BY,
                    backup: str | None = None, sleep=time.sleep) -> tuple[int, dict]:
    """`conditions_cli nya-parties` (plan D3): `save` writes `{doc, receivedRule}` (the
    current setting, or today's as a document, and the received rule) to `out`; `preview`
    prints what `src`'s `doc` would change; `apply` (an edited proposal) = preview without
    `confirm`, else backs up to `backup` (default `backups/nya-parties-<id>-<UTC stamp>.json`)
    and saves `src`'s doc through `nya_settings.apply`; `rollback` puts a backup back (doc,
    or no setting for `saved: false`, and its received rule) through `nya_settings.rollback`
    (dry run without `confirm`; with it, backs up first). ValueError (exit 2) for a missing /
    bad file."""
    from backend import nya_settings

    def snapshot() -> dict:
        cur = nya_settings.current(store, pid)
        return {"projectId": pid, "doc": cur["doc"], "saved": cur["saved"],
                "receivedRule": cp.received_definition(store, pid)}

    if action == "save":
        if not out:
            raise ValueError("save needs --out")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(snapshot(), indent=2, ensure_ascii=False),
                             encoding="utf-8")
        return 0, {"saved": out}
    if not src:
        raise ValueError(f"{action} needs --from")
    try:
        data = json.loads(Path(src).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"can't read {src}: {e}") from None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = Path(backup or f"backups/nya-parties-{pid}-{stamp}.json")

    def write_backup() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(snapshot(), indent=2, ensure_ascii=False),
                        encoding="utf-8")

    if action == "rollback":
        nya_settings.check_backup(data, pid)
        now = snapshot()
        plan = {"docNow": now["doc"] if now["saved"] else None,
                "docBack": data["doc"] if data["saved"] else None,
                "savedBack": data["saved"],
                "receivedRuleChanges": now["receivedRule"] != data["receivedRule"]}
        if not confirm:
            return 0, {"rollback": plan, "confirmed": False}
        write_backup()
        try:
            done = nya_settings.rollback(store, pid, data, by=by, sleep=sleep)
        except nya_settings.Refused as e:
            return 1, {"refused": e.code, "backup": str(path)}
        return 0, {"rollback": plan, "confirmed": True, "backup": str(path), **done}
    doc = data.get("doc") if isinstance(data, dict) else None
    if not isinstance(doc, dict):
        raise ValueError(f"{src} has no doc")
    try:
        got = nya_settings.preview(store, pid, doc)
    except nya_settings.Refused as e:
        raise ValueError(e.message) from None
    if action == "preview" or not confirm:
        return 0, {"preview": got, "confirmed": False}
    write_backup()
    try:
        done = nya_settings.apply(store, pid, doc, version=got["version"], preview_hash=None,
                                  by=by, sleep=sleep)
    except nya_settings.Refused as e:
        return 1, {"refused": e.code, "backup": str(path)}
    return 0, {"preview": got, "confirmed": True, "backup": str(path), **done}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.conditions_cli",
        description="Condition builder: received check, rules save / switch, NYA columns.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("received-check", help="compare stored received dates with the rule")
    chk.add_argument("--project", required=True, help="the project id")
    chk.add_argument("--live", action="store_true", help="also read ACC activity logs (read-only)")
    chk.add_argument("--sample", type=int, default=300, help="live: random RFIs outside scope")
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
    addc = sub.add_parser(
        "add-columns", help="list Received by NYA + Responded by NYA in every saved view",
        description="Show (default) or, with --confirm, add the locked NYA date columns "
                    "(Received by NYA, Responded by NYA) to every saved view, shared and "
                    "private (one saved hidden is shown). Idempotent; shared views audited. "
                    "Exit 1: a view changed meanwhile (run again). Exit 2: unknown project.")
    addc.add_argument("--project", required=True, help="the project id")
    addc.add_argument("--confirm", action="store_true", help="really update the views")
    addc.add_argument("--by", default=ADD_COLUMNS_BY, help="audit name (e.g. your upn)")
    addd = sub.add_parser(
        "add-due-columns",
        help="list NYA due (calculated) + Due (ACC) in every saved RFI and submittal view",
        description="Show (default) or, with --confirm, add both due dates (NYA due "
                    "(calculated), Due (ACC)) after Received by NYA to every saved RFI and "
                    "submittal view, shared and private (one saved hidden is shown), in one "
                    "transaction. Idempotent; shared views audited. Exit 1: a view changed "
                    "meanwhile (run again). Exit 2: unknown project.")
    addd.add_argument("--project", required=True, help="the project id")
    addd.add_argument("--confirm", action="store_true", help="really update the views")
    addd.add_argument("--by", default=ADD_DUE_COLUMNS_BY, help="audit name (e.g. your upn)")
    seed = sub.add_parser(
        "seed-submittal-views", help="create the submittal views sub-inc-N + All submittals",
        description="Show (default) or, with --confirm, create one shared submittal view per "
                    "RFI view inc-N plus 'All submittals', in one transaction. Idempotent. "
                    "Exit 2: unknown project or no 'inc' tag set.")
    seed.add_argument("--project", required=True, help="the project id")
    seed.add_argument("--confirm", action="store_true", help="really create the views")
    seed.add_argument("--by", default=SEED_BY, help="audit name (e.g. your upn)")
    pre = sub.add_parser(
        "presets", help="store setup-built view rules as label presets, or expand them back",
        description="adopt: every view whose rule is exactly a setup-built increment rule "
                    "(RFI or submittal) is stored as its label preset; hand-edited rules stay "
                    "as they are. expand: presets are written back as condition data, "
                    "byte-identical to before (rollback before deploying an older build). "
                    "Dry run without --confirm. With it: under the project's sync lock, one "
                    "transaction. Exit 1: the sync lock never came free, a view changed "
                    "meanwhile, or a preset can't be expanded. Exit 2: unknown project.")
    pre.add_argument("action", choices=("adopt", "expand"))
    pre.add_argument("--project", required=True, help="the project id")
    pre.add_argument("--confirm", action="store_true", help="really update the views")
    pre.add_argument("--by", default=PRESETS_BY, help="audit name (e.g. your upn)")
    nya = sub.add_parser(
        "nya-parties", help='"What counts as NYA": save / preview / apply / rollback (DB only)',
        description="save: write the current setting to a file. preview: print what a file's "
                    "setting would change (counts + examples; nothing written). apply: dry run "
                    "without --confirm; with it, backs up the current setting and received "
                    "rule, then saves the file's setting (an edited proposal) under the RFI "
                    "and submittal sync locks (the route's path). rollback --from <backup>: "
                    "dry run without --confirm; with it, backs up, then puts the backup's "
                    "setting (saved: false = no setting) and received rule back in one "
                    "transaction under both sync locks and re-derives (marks stay). Exit 1: a sync held a lock, or the setting changed "
                    "meanwhile. Exit 2: unknown project or a bad file.")
    nya.add_argument("action", choices=("save", "preview", "apply", "rollback"))
    nya.add_argument("--project", required=True, help="the project id")
    nya.add_argument("--out", help="save: the file to write")
    nya.add_argument("--from", dest="src", help="preview / apply: the setting file; rollback: the backup")
    nya.add_argument("--confirm", action="store_true", help="apply / rollback: really save")
    nya.add_argument("--by", default=RULES_BY, help="audit name (e.g. your upn)")
    nya.add_argument("--backup", help="apply / rollback: backup file "
                                      "(default backups/nya-parties-...)")
    args = parser.parse_args(argv)

    pool = None
    code = 0
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        if args.cmd == "add-columns":
            code, out = add_columns(store, args.project, confirm=args.confirm, by=args.by)
        elif args.cmd == "add-due-columns":
            code, out = add_due_columns(store, args.project, confirm=args.confirm, by=args.by)
        elif args.cmd == "seed-submittal-views":
            code, out = seed_submittal_views(store, args.project, confirm=args.confirm,
                                             by=args.by)
        elif args.cmd == "presets":
            code, out = presets_cmd(store, args.project, args.action, confirm=args.confirm,
                                    by=args.by)
        elif args.cmd == "rules":
            code, out = _rules_cmd(store, args)
        elif args.cmd == "nya-parties":
            code, out = nya_parties_cmd(store, args.project, args.action, out=args.out,
                                        src=args.src, confirm=args.confirm, by=args.by,
                                        backup=args.backup)
        else:
            client = _client_for(store, args.project) if args.live else None
            lines = received_check(store, args.project, live_client=client, sample=args.sample)
            out = {"projectId": args.project, "differences": len(lines), "lines": lines}
            code = 1 if lines else 0
    except RulesRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
