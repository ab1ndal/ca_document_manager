"""The condition model: JSON shape, limits, operators per field kind, validation messages and
the plain-language description.

Pure (no I/O). Fields are referenced by catalog key, options by id; every text returned here
names fields, options, people and tag sets by name only (spec "No ids in the UI").
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal, Union

from backend import item_kinds
from backend.acc.fields import VIEW_ONLY_KEYS
from backend.catalog import Catalog
from backend.fields import UNNAMED_FIELD

if TYPE_CHECKING:
    from backend.conditions.tags import TagSet

CONDITION_VERSION = 1
MAX_DEPTH = 4
MAX_LEAVES = 50
MAX_VALUES = 200
MAX_TAG_SETS = 20
# JSON nesting (dicts and lists) a condition body may have; a valid condition at MAX_DEPTH is
# about 15 deep, so this only stops hostile or broken input before recursive code runs.
MAX_JSON_DEPTH = 64

CONNECTION_PERSON = "The connected ACC account"
NYA_PERSON = "NYA (company, roles and people)"
CONNECTION_REF = {"ref": "connection"}
NYA_REF = {"ref": "nya"}  # the project's "What counts as NYA" set (`backend.nya_parties`)
ALL_IN_SCOPE = "All RFIs in scope"

# Engine pseudo-fields (not catalog fields; the keys are reserved by the catalog):
# key -> (display name, kind).
PSEUDO_FIELDS: dict[str, tuple[str, str]] = {
    "daysOpen": ("Days open", "number"),
    "anyText": ("Any text (title, question, RFI #)", "text"),
}
# Per document kind (submittals: "Days held" and "Received by NYA" are catalog fields of
# their own, from the derived values; "Days open" is RFI-only).
PSEUDO_FIELDS_BY_KIND: dict[str, dict[str, tuple[str, str]]] = {
    "rfi": PSEUDO_FIELDS,
    "submittal": {"anyText": ("Any text (number, title, spec)", "text")},
}
# The key holding the item's state per kind (operator kind "status").
STATE_KEYS = {"rfi": "status", "submittal": "state"}
DUE_DATE_KEY = "dueDate"
# Due dates "is overdue" may test: ACC's (RFI `dueDate`, submittal `nyaDueDate` = NYA's task,
# `dueDate` = the submittal's) and ours (`nyaReviewDue`: Received by NYA + the review time).
DUE_DATE_KEYS = frozenset({DUE_DATE_KEY, "nyaDueDate", "nyaReviewDue"})
# RFI view-only keys a highlight rule may read anyway: the view puts their value on the data
# it highlights (`views.ViewService._row`); view rules, scope and filters never see one.
HIGHLIGHT_KEYS = frozenset({"nyaReviewDue"})
CONDITION_OTHER_KIND = "This condition is for a different kind of item"
UNKNOWN_FIELD = "A field this condition uses doesn't exist for this kind of item"

OPERATORS: dict[str, tuple[str, ...]] = {
    "status": ("in",),
    "options": ("in", "has_value", "is_empty", "has_tag"),
    "location": ("in", "has_value", "is_empty"),
    "people": ("in", "is_empty"),
    "date": ("overdue", "within_next_days", "within_last_days", "more_than_days_ago",
             "before", "after", "is_empty"),
    "number": ("more_than", "at_most"),
    "text": ("contains", "has_tag"),
    "complex": (),
    "unknown": (),
}

_GROUP_OPS = ("all", "any", "none")
_GROUP_WORDS = {"all": "All of", "any": "Any of", "none": "None of"}
_MATCHES = ("clean", "any", "other", "none")
_LEAF_KEYS = frozenset({"field", "op", "values", "value", "tag", "match", "label"})
_DAY_OPS = frozenset({"within_next_days", "within_last_days", "more_than_days_ago"})
_NUMBER_OPS = frozenset({"more_than", "at_most"})
_DATE_OPS = frozenset({"before", "after"})
_NO_ARG_OPS = frozenset({"has_value", "is_empty", "overdue"})
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_UNREADABLE = "This filter could not be read"
_NEWER = "This filter was saved by a newer version of the app"
TOO_DEEP = f"Groups can be nested at most {MAX_DEPTH} deep"


# ---------------------------------------------------------------- types

@dataclass(frozen=True)
class ConditionContext:
    catalog: Catalog
    tag_sets: Mapping[str, TagSet]
    connection_user_id: str | None
    people_names: Mapping[str, str]
    now_pt: datetime
    kind: str = "rfi"  # the document kind the condition reads (`item_kinds.ALL_KINDS`)
    highlight: bool = False  # a highlight rule's: may read `HIGHLIGHT_KEYS` too
    # "What counts as NYA" (`nya_parties.NyaSet`); None = no document saved: `{"ref": "nya"}`
    # is the connected account alone, exactly as `{"ref": "connection"}`
    nya: object | None = None


@dataclass(frozen=True)
class CompileError:
    """A value returned (never raised) when a condition can't be used."""
    messages: tuple[str, ...]


@dataclass(frozen=True)
class Group:
    op: Literal["all", "any", "none"]
    children: tuple[Node, ...]
    label: str | None


@dataclass(frozen=True)
class Leaf:
    field: str
    op: str
    values: tuple
    value: int | str | None
    tag: str | None
    match: Literal["clean", "any", "other", "none"] | None
    label: str | None


Node = Union[Group, Leaf]


class _Unreadable(Exception):
    pass


class _TooDeep(Exception):
    pass


# ---------------------------------------------------------------- parse

def _opt_str(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise _Unreadable
    return value


def _parse_node(node, depth: int = 0) -> Node:
    """`depth` = groups above `node`; a group deeper than MAX_DEPTH stops the parse there, so
    any nesting (however deep) is rejected without recursing through it."""
    if not isinstance(node, dict):
        raise _Unreadable
    if "field" in node:
        if not set(node) <= _LEAF_KEYS or not isinstance(node["field"], str) \
                or not isinstance(node.get("op"), str):
            raise _Unreadable
        values = node.get("values", [])
        value = node.get("value")
        if not isinstance(values, list) or (
                value is not None and not isinstance(value, (int, str))):
            raise _Unreadable
        match = node.get("match")
        if match is not None and match not in _MATCHES:
            raise _Unreadable
        return Leaf(node["field"], node["op"], tuple(values), value, _opt_str(node.get("tag")),
                    match, _opt_str(node.get("label")))
    ops = [k for k in _GROUP_OPS if k in node]
    if len(ops) != 1 or not set(node) <= {ops[0], "label"} or not isinstance(node[ops[0]], list):
        raise _Unreadable
    if depth >= MAX_DEPTH:
        raise _TooDeep
    return Group(ops[0], tuple(_parse_node(c, depth + 1) for c in node[ops[0]]),
                 _opt_str(node.get("label")))


def _depth(node: Node) -> int:
    if isinstance(node, Leaf):
        return 0
    return 1 + max((_depth(c) for c in node.children), default=0)


def parse(cond: dict) -> tuple[str, Node] | CompileError:
    """`(kind, root)`, or a `CompileError` for an unknown version, a bad shape or a broken
    depth/leaf limit."""
    if not isinstance(cond, dict):
        return CompileError((_UNREADABLE,))
    if cond.get("v") != CONDITION_VERSION:
        return CompileError((_NEWER,))
    if cond.get("kind") not in item_kinds.ALL_KINDS or "root" not in cond:
        return CompileError((_UNREADABLE,))
    try:
        root = _parse_node(cond["root"])
    except _Unreadable:
        return CompileError((_UNREADABLE,))
    except _TooDeep:
        return CompileError((TOO_DEEP,))
    messages = []
    if sum(1 for _ in leaves(root)) > MAX_LEAVES:
        messages.append(f"A condition can have at most {MAX_LEAVES} rules")
    if messages:
        return CompileError(tuple(messages))
    return cond["kind"], root


def too_deep(value, limit: int = MAX_JSON_DEPTH) -> bool:
    """True when the JSON `value` nests dicts/lists more than `limit` deep. Iterative, so a
    request body can be checked before anything recursive (deepcopy, parse) touches it."""
    stack = [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        if level > limit:
            return True
        stack.extend((c, level + 1) for c in children)
    return False


def leaves(node: Node) -> Iterator[Leaf]:
    if isinstance(node, Leaf):
        yield node
        return
    for child in node.children:
        yield from leaves(child)


def _leaves_of(cond: dict) -> list[Leaf]:
    parsed = parse(cond)
    return [] if isinstance(parsed, CompileError) else list(leaves(parsed[1]))


def referenced_tag_sets(cond: dict) -> set[str]:
    return {lf.tag for lf in _leaves_of(cond) if lf.tag}


def referenced_fields(cond: dict) -> set[str]:
    return {lf.field for lf in _leaves_of(cond)}


# ---------------------------------------------------------------- kinds and names

def pseudo_fields(kind: str) -> dict[str, tuple[str, str]]:
    """The engine pseudo-fields of a document kind (RFI: `PSEUDO_FIELDS`)."""
    return PSEUDO_FIELDS_BY_KIND.get(kind, PSEUDO_FIELDS)


def _catalog_kind(catalog: Catalog) -> str:
    return getattr(catalog, "item_kind", "rfi") or "rfi"


def kind_of(field_key: str, catalog: Catalog) -> str | None:
    """The operator kind of a field, read from the catalog of its document kind (the state
    key, `status` for RFIs and `state` for submittals, is "status"); None when the key is
    unknown (no data: only `is_empty` and `has_tag` with match "none" hold)."""
    kind = _catalog_kind(catalog)
    if field_key == STATE_KEYS.get(kind, "status"):
        return "status"
    pseudo = pseudo_fields(kind)
    if field_key in pseudo:
        return pseudo[field_key][1]
    f = catalog.field(field_key)
    return f.value_kind if f is not None else None


def _field_name(field_key: str, catalog: Catalog) -> str:
    pseudo = pseudo_fields(_catalog_kind(catalog))
    if field_key in pseudo:
        return pseudo[field_key][0]
    f = catalog.field(field_key)
    return f.label if f is not None else UNNAMED_FIELD


def _allowed_ops(field_key: str, kind: str) -> tuple[str, ...]:
    ops = OPERATORS.get(kind, ())
    return ops if field_key in DUE_DATE_KEYS else tuple(o for o in ops if o != "overdue")


def _op_text(op: str) -> str:
    return op.replace("_", " ")


# ---------------------------------------------------------------- validate

def _args_taken(leaf: Leaf) -> set[str]:
    if leaf.op in ("in", "contains"):
        return {"values"}
    if leaf.op in _NO_ARG_OPS:
        return set()
    if leaf.op == "has_tag":
        return {"tag", "match"} if leaf.match == "none" else {"tag", "match", "values"}
    return {"value"}


def _args_given(leaf: Leaf) -> set[str]:
    given = {"values"} if leaf.values else set()
    for arg in ("value", "tag", "match"):
        if getattr(leaf, arg) is not None:
            given.add(arg)
    return given


def _is_day_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_iso_date(value) -> bool:
    if not isinstance(value, str) or not _ISO_DATE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid_value(kind: str, op: str, v) -> bool:
    if op == "has_tag":
        return isinstance(v, int) and not isinstance(v, bool)
    if kind == "people":
        return v == CONNECTION_REF or v == NYA_REF or (
            isinstance(v, dict) and set(v) == {"person"} and isinstance(v["person"], str)
            and bool(v["person"]))
    return isinstance(v, str) and bool(v.strip())


def _leaf_message(leaf: Leaf, ctx: ConditionContext) -> str | None:
    if (ctx.kind == "rfi" and leaf.field in VIEW_ONLY_KEYS
            and not (ctx.highlight and leaf.field in HIGHLIGHT_KEYS)):
        # computed for the RFI table only: no value in conditions
        return f"{_field_name(leaf.field, ctx.catalog)} can't be used in a condition"
    kind = kind_of(leaf.field, ctx.catalog)
    if kind is None:
        # RFIs: an unknown key holds no data (not an error). Other kinds read an allow-list
        # (their built-ins and catalog fields): any other key is refused, never probed.
        return None if ctx.kind == "rfi" else UNKNOWN_FIELD
    name = _field_name(leaf.field, ctx.catalog)
    op = _op_text(leaf.op)
    if leaf.op not in _allowed_ops(leaf.field, kind):
        return f"{name}: '{op}' can't be used on this field"
    taken = _args_taken(leaf)
    if _args_given(leaf) - taken:
        return f"{name}: '{op}' doesn't take a value"
    if leaf.op in _DAY_OPS and not _is_day_count(leaf.value):
        return f"{name}: '{op}' needs a number of days"
    if leaf.op in _NUMBER_OPS and not _is_day_count(leaf.value):
        return f"{name}: '{op}' needs a number"
    if leaf.op in _DATE_OPS and not _is_iso_date(leaf.value):
        return f"{name}: '{op}' needs a date"
    if leaf.op == "has_tag" and leaf.tag is None:
        return f"{name}: '{op}' needs a tag set"
    if leaf.op == "has_tag" and leaf.match is None:
        return f"{name}: '{op}' needs to say which tags count"
    if "values" in taken and not leaf.values:
        return f"{name}: '{op}' needs at least one value"
    if len(leaf.values) > MAX_VALUES:
        return f"{name}: at most {MAX_VALUES} values"
    if not all(_valid_value(kind, leaf.op, v) for v in leaf.values):
        return f"{name}: some values are not valid"
    if leaf.op == "has_tag":
        tag_set = ctx.tag_sets.get(leaf.tag)
        if tag_set is None:
            return f"{name}: this tag set no longer exists"
        for v in leaf.values:
            if not tag_set.values_from <= v <= tag_set.values_to:
                return f"{name}: {tag_set.name} has no value {v}"
    return None


def validate(cond: dict, ctx: ConditionContext, *, require_leaf: bool = False) -> list[str]:
    """Plain-language messages (each once, in tree order); empty = the condition is valid.
    Unknown field keys are not an error (no data: only `is_empty` and a "none" `has_tag` hold)."""
    parsed = parse(cond)
    if isinstance(parsed, CompileError):
        return list(parsed.messages)
    if parsed[0] != ctx.kind:
        return [CONDITION_OTHER_KIND]
    all_leaves = list(leaves(parsed[1]))
    messages = [m for m in (_leaf_message(lf, ctx) for lf in all_leaves) if m]
    if require_leaf and not all_leaves:
        messages.append("Add at least one condition")
    return list(dict.fromkeys(messages))


# ---------------------------------------------------------------- describe

def _unknown_text(n: int) -> str:
    return "1 value is no longer known" if n == 1 else f"{n} values are no longer known"


def _value_texts(leaf: Leaf, kind: str | None, ctx: ConditionContext) -> list[str]:
    texts: list[str] = []
    unknown = 0
    if kind == "people":
        for v in leaf.values:
            if v == CONNECTION_REF:
                texts.append(CONNECTION_PERSON)
            elif v == NYA_REF:
                texts.append(NYA_PERSON)
            elif isinstance(v, dict) and v.get("person") in ctx.people_names:
                texts.append(ctx.people_names[v["person"]])
            else:
                unknown += 1
    else:
        ids = [v for v in leaf.values if isinstance(v, str)]
        unknown = len(leaf.values) - len(ids)
        res = ctx.catalog.resolve(leaf.field, ids)
        for oid in dict.fromkeys(ids):
            if oid in res.named:
                texts.append(res.named[oid])
            elif oid in res.unnamed:
                texts.append(res.field.option(oid).label)  # "Unnamed option N"
            else:
                unknown += 1
    if unknown:
        texts.append(_unknown_text(unknown))
    return texts


def _days(n) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _date_text(value: str) -> str:
    d = date.fromisoformat(value)
    return f"{d:%b} {d.day}, {d.year}"


def _describe_leaf(leaf: Leaf, ctx: ConditionContext) -> str:
    if leaf.label:
        return leaf.label
    name = _field_name(leaf.field, ctx.catalog)
    op = leaf.op
    if op == "in":
        values = _value_texts(leaf, kind_of(leaf.field, ctx.catalog), ctx)
        return f"{name} is any of {', '.join(values)}"
    if op == "contains":
        return f"{name} contains any of " + ", ".join(f'"{v}"' for v in leaf.values)
    if op == "has_tag":
        tag_set = ctx.tag_sets.get(leaf.tag)
        if tag_set is None:
            return f"{name} has a tag that is no longer known"
        word = tag_set.word
        if leaf.match == "other":
            return f"{name} has a different {word} tag"
        if leaf.match == "none":
            return f"{name} has no {word} tag"
        text = f"{name} has tag {word} " + ", ".join(str(v) for v in leaf.values)
        return text + ", incl. misspellings" if leaf.match == "any" else text
    fixed = {"has_value": "has any value", "is_empty": "is empty", "overdue": "is overdue"}
    if op in fixed:
        return f"{name} {fixed[op]}"
    if op in _DATE_OPS:
        return f"{name} is {op} {_date_text(leaf.value)}"
    words = {"within_next_days": "is within the next {}", "within_last_days":
             "was within the last {}", "more_than_days_ago": "is more than {} ago",
             "more_than": "more than {}", "at_most": "at most {}"}
    return f"{name} " + words[op].format(_days(leaf.value))


def _describe_node(node: Node, ctx: ConditionContext, top: bool) -> str:
    if isinstance(node, Leaf):
        return _describe_leaf(node, ctx)
    if node.label:
        return node.label
    if top and node.op == "all":
        if not node.children:
            return ALL_IN_SCOPE
        return " and ".join(_describe_node(c, ctx, False) for c in node.children)
    inner = "; ".join(_describe_node(c, ctx, False) for c in node.children)
    return f"{_GROUP_WORDS[node.op]} ({inner})"


def describe(cond: dict, ctx: ConditionContext) -> str:
    """A plain-language summary; names only, never ids. An unreadable condition gives the
    reason it can't be used."""
    parsed = parse(cond)
    if isinstance(parsed, CompileError):
        return parsed.messages[0]
    return _describe_node(parsed[1], ctx, True)
