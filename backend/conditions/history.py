"""The "received by NYA" date from the activity history (pure, no I/O).

A project's definition (`app_config` key `received:rfi`) is a condition plus a fallback: the
RFI was received at the earliest activity entry where the condition holds on the entry's RFI
snapshot or on its changed values. People leaves keep the activity log's semantics
(`activity._mentions`): ids nested anywhere, substring of plain text.
"""
from __future__ import annotations

from datetime import datetime

from backend.acc.fields import BUILTIN_RFI_FIELDS, VIEW_ONLY_KEYS
from backend.conditions import engine
from backend.conditions.engine import Compiled
from backend.conditions.model import (CONDITION_VERSION, CompileError, ConditionContext, Group,
                                      kind_of, leaves, parse)
from backend.conditions.fields import PT
from backend.nya_parties import ENTRY_DAY
from backend.rfi_columns import parse_ts

__all__ = ["DEFAULT_RECEIVED", "LEGACY_RECEIVED", "NYA_RECEIVED", "RECEIVED_LEAF_KINDS",
           "check_received_definition", "compile_received", "received_at", "received_value"]

RECEIVED_LEAF_KINDS = ("status", "options", "people")
WHEN = "first_true_in_history"
# NYA took part = assignee or co-reviewer (closed RFIs in the views); projects without a
# stored `received:rfi` (created after migration 12) use it.
DEFAULT_RECEIVED: dict = {
    "v": 1, "kind": "rfi", "when": WHEN,
    "condition": {"any": [{"field": "assignedTo", "op": "in",
                           "values": [{"ref": "connection"}]},
                          {"field": "coReviewers", "op": "in",
                           "values": [{"ref": "connection"}]}]},
    "fallback": ["openedAt", "createdAt"]}
# The default rule over "What counts as NYA" (`{"ref": "nya"}`): the confirm of the shared
# NYA-parties setting switches a stored rule to it (`nya_ref_rule`). Not the default for
# projects without a stored rule: `DEFAULT_RECEIVED` is hashed into their stored received /
# involvement hashes, so changing it would re-derive and regroup every such project.
NYA_RECEIVED: dict = {
    "v": 1, "kind": "rfi", "when": WHEN,
    "condition": {"any": [{"field": "assignedTo", "op": "in", "values": [{"ref": "nya"}]},
                          {"field": "coReviewers", "op": "in", "values": [{"ref": "nya"}]}]},
    "fallback": ["openedAt", "createdAt"]}


def nya_ref_rule(defn: dict) -> tuple[dict, bool]:
    """`defn` with every `{"ref": "connection"}` people value replaced by `{"ref": "nya"}`
    (other values kept), and whether anything changed (a rule without such a value: False,
    the RFIs won't change)."""
    import copy

    out = copy.deepcopy(defn)
    changed = False
    stack = [out]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get("values"), list):
                new = [{"ref": "nya"} if v == {"ref": "connection"} else v for v in item["values"]]
                if new != item["values"]:
                    changed = True
                    item["values"] = _dedupe(new)  # one nya ref, order kept
            stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            stack.extend(item)
    return out, changed


def _dedupe(values: list) -> list:
    import json

    seen, out = set(), []
    for v in values:
        k = json.dumps(v, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


# The assignee-only rule every project had before closed RFIs in the views; migration 12 pins
# it (as a literal, `db._LEGACY_RECEIVED_JSON`) for existing projects without a stored rule.
LEGACY_RECEIVED: dict = {
    "v": 1, "kind": "rfi", "when": WHEN,
    "condition": {"all": [{"field": "assignedTo", "op": "in",
                           "values": [{"ref": "connection"}]}]},
    "fallback": ["openedAt", "createdAt"]}

_UNUSABLE = "The received-by rule could not be read"
_NO_ABSENCE = ("Received-by rules can't use \"is empty\" or \"None of\": an activity entry "
               "only lists what changed, so almost every entry would match")
_FALLBACK_KEYS = frozenset(f["key"] for f in BUILTIN_RFI_FIELDS
                           if f["type"] in ("datetime", "date")) - {"receivedByNyaAt"} - VIEW_ONLY_KEYS


def _as_condition(condition) -> dict:
    """The stored `condition` is a bare root node; a full condition (`v`/`kind`/`root`) is
    accepted too."""
    if isinstance(condition, dict) and "root" in condition:
        return condition
    return {"v": CONDITION_VERSION, "kind": "rfi", "root": condition}


def _shape_problem(defn) -> str | None:
    if not isinstance(defn, dict) or defn.get("v") != 1 or defn.get("kind") != "rfi" \
            or defn.get("when") != WHEN or "condition" not in defn:
        return _UNUSABLE
    fallback = defn.get("fallback")
    if not isinstance(fallback, list) or not all(
            isinstance(k, str) and k in _FALLBACK_KEYS for k in fallback):
        return "The received-by fallback must name date fields of the RFI"
    return None


def _groups(node):
    if isinstance(node, Group):
        yield node
        for child in node.children:
            yield from _groups(child)


def check_received_definition(defn, ctx: ConditionContext) -> list[str]:
    """Plain-language problems with a definition; empty = usable. Only status, option and
    people rules (what activity entries carry), at least one, nothing time-dependent, and no
    rule that holds on an absent value ("is empty", "None of"): a field an entry does not
    carry counts as empty, so such a rule matches nearly every entry."""
    problem = _shape_problem(defn)
    if problem:
        return [problem]
    cond = _as_condition(defn["condition"])
    compiled = engine._compile(cond, ctx, {}, require_leaf=True, people_match="mentions")
    if isinstance(compiled, CompileError):
        return list(compiled.messages)
    _kind, root = parse(cond)
    if any(kind_of(lf.field, ctx.catalog) not in (*RECEIVED_LEAF_KINDS, None)
           for lf in leaves(root)):
        return ["Received-by rules can only use status, option and people fields"]
    if any(lf.op == "is_empty" for lf in leaves(root)) or any(
            g.op == "none" for g in _groups(root)):
        return [_NO_ABSENCE]
    if compiled.time_dependent:
        return ["Received-by rules cannot depend on today's date"]
    return []


def compile_received(defn, ctx: ConditionContext) -> Compiled | CompileError:
    """The definition's condition, compiled with history people matching; a `CompileError`
    (returned) when `check_received_definition` finds a problem."""
    messages = check_received_definition(defn, ctx)
    if messages:
        return CompileError(tuple(messages))
    return engine.compile(_as_condition(defn["condition"]), ctx, people_match="mentions")


def _partial(entry: dict) -> dict:
    """The entry's changed values as a partial RFI record: `propertyName -> [newValue, ...]`, custom
    attribute changes as `customAttributes` entries."""
    record: dict = {}
    custom: list[dict] = []
    for diff in entry.get("differences") or []:
        if not isinstance(diff, dict):
            continue
        if diff.get("customAttributeId"):
            custom.append({"id": diff["customAttributeId"], "value": diff.get("newValue")})
        elif diff.get("propertyName"):
            name = str(diff["propertyName"])
            # legacy treats any property naming "assignedTo" as the assignment
            key = "assignedTo" if "assignedto" in name.lower() else name
            record.setdefault(key, []).append(diff.get("newValue"))  # every newValue is seen
    if custom:
        record["customAttributes"] = custom
    return record


def _holds(entry: dict, compiled: Compiled) -> bool:
    snapshot = entry.get("rfi")
    if isinstance(snapshot, dict) and compiled.matches(snapshot):
        return True
    return compiled.matches(_partial(entry))


def received_at(activities, compiled: Compiled) -> datetime | None:
    """Earliest `published` of an entry where the condition holds on its snapshot or on its
    changed values; entries without a readable `published` are skipped."""
    best: datetime | None = None
    for entry in activities or []:
        if not isinstance(entry, dict):
            continue
        try:
            at = parse_ts(entry.get("published"))
        except (TypeError, ValueError):
            continue
        if at is None or (best is not None and at >= best):
            continue
        # people taken out of "What counts as NYA" count only for entries up to their day
        token = ENTRY_DAY.set(at.astimezone(PT).date() if at.tzinfo else at.date())
        try:
            held = _holds(entry, compiled)
        finally:
            ENTRY_DAY.reset(token)
        if held:
            best = at
    return best


def received_value(data: dict, derived_at: datetime | None, defn: dict) -> datetime | None:
    """The history time, else the first readable `fallback` field of the RFI."""
    if derived_at is not None:
        return derived_at
    for key in defn.get("fallback") or []:
        try:
            at = parse_ts(data.get(key))
        except (TypeError, ValueError):
            at = None
        if at is not None:
            return at
    return None
