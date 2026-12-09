"""Starter view presets (pure, no I/O): the increment rule as condition data for any tag set,
the "All RFIs" view and the column helpers every view listing uses.

The increment rule is "a doubt only on a mismatch" (CLAUDE.md "Increments"): an RFI is listed
in every increment its type, Increment field or title names, and needs review only when they
disagree or the question alone mentions it. The UCSF views (written by the retired legacy
migration with the `inc` 1-6 tag set) hold this rule as stored data; tests pin it against the
frozen legacy oracle (`tests/data/legacy_oracle.json`).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.conditions.model import MAX_LEAVES, ConditionContext, kind_of
from backend.conditions.tags import TagSet, findings_key
from backend.fields import _UUID, UNNAMED_FIELD
from backend.store import new_view_id, normalize_view_columns

__all__ = ["DEFAULT_FIELDS", "EMPTY_FILTER", "LABEL_PLACES", "MAX_INCREMENT_VALUES",
           "TOO_MANY_INCREMENTS", "CompiledLabel", "LabelResult", "LabelRule",
           "LabelRuleError", "all_rfis_view", "column_keys", "compile_label", "evaluate_label",
           "expand_label", "increment_base_filter", "increment_views", "is_label_rule",
           "match_label", "max_increment_values", "starter_columns",
           "submittal_increment_base_filter", "submittal_increment_view",
           "too_many_increments", "view_columns", "base_conditions", "base_has_review",
           "base_tag_set_ids", "describe_label"]

TYPE, TITLE, QUESTION = "rfiTypeId", "title", "question"
# Leaf labels by field; any other field is the project's Increment field (found by name,
# `named_fields.increment_field`, and passed in: never a hard-coded id).
_LABELS = {TYPE: "Type names {word} {m}", TITLE: "Title tag {word} {m}",
           QUESTION: "Question mentions {word} {m}"}
_FIELD_LABEL = "Increment field says {word} {m}"
ALL_RFIS = "All RFIs"
ALL_SUBMITTALS = "All submittals"


def _cond(root: dict, kind: str = "rfi") -> dict:
    return {"v": 1, "kind": kind, "root": root}


EMPTY_FILTER: dict = _cond({"all": []})


def _values(tag_set: dict) -> range:
    v = tag_set["values"]
    return range(int(v["from"]), int(v["to"]) + 1)


# The include half with an Increment field has 9 + 6 * values leaves (each "shares a value"
# check is one pair of leaves per value), and a condition holds at most MAX_LEAVES: 6 values.
# Without the field the include half has 4 + 2 * values leaves (review 3 + 2 * values): 23.
# There is no other cap: the phases are the admin's (any word, any range that fits).
MAX_INCREMENT_VALUES = (MAX_LEAVES - 9) // 6
TOO_MANY_INCREMENTS = f"Up to {MAX_INCREMENT_VALUES} increments."


def max_increment_values(with_field: bool) -> int:
    """The most values one increment rule fits (MAX_LEAVES conditions per rule)."""
    return MAX_INCREMENT_VALUES if with_field else (MAX_LEAVES - 4) // 2


def too_many_increments(count: int, with_field: bool) -> str:
    """The plain message for a range wider than `max_increment_values(with_field)`."""
    cap = max_increment_values(with_field)
    how = "when the Increment field is used" if with_field else "without the Increment field"
    return (f"{count} phases don't fit in one view rule: a rule holds at most {MAX_LEAVES} "
            f"conditions, enough for up to {cap} phases {how}.")


def tag_leaf(tag_set: dict, field: str, match: str, m: int | None = None) -> dict:
    """A `has_tag` leaf on `field` for the tag set (`match` none / any / clean; `m` a value)."""
    leaf = {"field": field, "op": "has_tag", "tag": tag_set["id"], "match": match}
    if m is not None:
        leaf["values"] = [m]
        leaf["label"] = _LABELS.get(field, _FIELD_LABEL).format(word=tag_set["word"], m=m)
    return leaf


def review_rule(tag_set: dict, n: int, field: str | None) -> dict:
    """Any mention of n, except a question-only mention when the title's clean tag and the
    Increment field `field` (or the type) agree on some value. `field` None: the type is the
    only reference."""
    refs = (TYPE,) if field is None else (TYPE, field)
    settled = [{"all": [tag_leaf(tag_set, TITLE, "clean", m), tag_leaf(tag_set, ref, "any", m)]}
               for m in _values(tag_set) for ref in refs]
    return {"any": [*(tag_leaf(tag_set, ref, "any", n) for ref in refs),
                    tag_leaf(tag_set, TITLE, "any", n),
                    {"all": [tag_leaf(tag_set, QUESTION, "any", n), {"none": settled}]}]}


def shares(tag_set: dict, a: str, b: str) -> list[dict]:
    """`a` and `b` name a common value (one `all` per value)."""
    return [{"all": [tag_leaf(tag_set, a, "any", m), tag_leaf(tag_set, b, "any", m)]}
            for m in _values(tag_set)]


def increment_base_filter(n: int, increment_key: str | None, tag_set: dict) -> dict:
    """The increment rule for value `n` of `tag_set` as a base filter: include unless a
    mismatch: the Increment field (`increment_key`) names n and shares a value with the title
    and with the type (each when it names any); or the field is empty and the type names n and
    shares one with the title; or neither names any and the title names n. Review = any
    mention of n (question-only rule as `review_rule`). `increment_key` None: no field leaves,
    the type is the only reference. ValueError when n is outside the tag set's range or the
    range is wider than `max_increment_values` (the rule would not fit in one condition)."""
    count = len(_values(tag_set))
    if count > max_increment_values(increment_key is not None):
        raise ValueError(too_many_increments(count, increment_key is not None))
    if n not in _values(tag_set):
        raise ValueError(f"{n} is outside {tag_set['word']} "
                         f"{tag_set['values']['from']}-{tag_set['values']['to']}")
    T, D, Ti = TYPE, increment_key, TITLE
    tag = lambda *a: tag_leaf(tag_set, *a)  # noqa: E731
    by_type = [tag(T, "any", n), {"any": [tag(Ti, "none"), *shares(tag_set, Ti, T)]}]
    by_title = [tag(T, "none"), tag(Ti, "any", n)]
    if D is None:
        include = {"any": [{"all": by_type}, {"all": by_title}]}
    else:
        include = {"any": [
            {"all": [tag(D, "any", n), {"any": [tag(Ti, "none"), *shares(tag_set, Ti, D)]},
                     {"any": [tag(T, "none"), *shares(tag_set, T, D)]}]},
            {"all": [tag(D, "none"), *by_type]},
            {"all": [tag(D, "none"), *by_title]}]}
    return {"include": _cond(include), "review": _cond(review_rule(tag_set, n, D))}


# ---------------------------------------------------------------- submittal increments

SUB_TITLE, SUB_DESCRIPTION, SUB_SPEC_TITLE = "title", "description", "specTitle"
_SUB_LABELS = {SUB_TITLE: "Title tag {word} {m}",
               SUB_DESCRIPTION: "Description mentions {word} {m}",
               SUB_SPEC_TITLE: "Spec title mentions {word} {m}"}
SUBMITTAL_VIEW_PREFIX = "sub-"


def _sub_tag(tag_set: dict, field: str, match: str, m: int) -> dict:
    return {"field": field, "op": "has_tag", "tag": tag_set["id"], "match": match,
            "values": [m], "label": _SUB_LABELS[field].format(word=tag_set["word"], m=m)}


def submittal_increment_base_filter(n: int, tag_set: dict) -> dict:
    """The submittal increment rule for value `n` (Definitions "Submittal base filter";
    submittals have no Increment field, so text only): include = a clean tag for n in the
    title; review = a misspelled tag for n in the title (a clean one is included first), or a
    tag for n in the description / spec title while the title names no n. Submittal-kind
    conditions on `title` / `description` / `specTitle` only (never the RFI builders).
    ValueError when n is outside the tag set's range."""
    if n not in _values(tag_set):
        raise ValueError(f"{n} is outside {tag_set['word']} "
                         f"{tag_set['values']['from']}-{tag_set['values']['to']}")
    title_any = _sub_tag(tag_set, SUB_TITLE, "any", n)
    elsewhere = {"any": [_sub_tag(tag_set, SUB_DESCRIPTION, "any", n),
                         _sub_tag(tag_set, SUB_SPEC_TITLE, "any", n)]}
    return {"include": _cond(_sub_tag(tag_set, SUB_TITLE, "clean", n), kind="submittal"),
            "review": _cond({"any": [title_any,
                                     {"all": [elsewhere, {"none": [dict(title_any)]}]}]},
                            kind="submittal")}


def submittal_increment_view(rfi_view: dict, n: int, tag_set: dict, columns: list[dict]
                             ) -> dict:
    """The submittal copy of an RFI increment view `inc-N`: id `sub-inc-N` (view ids are
    unique per project across kinds), the RFI view's name, shared, an empty filter and the
    submittal increment rule."""
    return {"id": SUBMITTAL_VIEW_PREFIX + rfi_view["id"], "name": rfi_view["name"],
            "visibility": "shared", "filter": _cond({"all": []}, kind="submittal"),
            "base_filter": submittal_increment_base_filter(n, tag_set), "query": "",
            "columns": [dict(c) for c in columns]}


# ---------------------------------------------------------------- columns

_BUILTINS = {b["key"]: b for b in BUILTIN_RFI_FIELDS}

# The columns of a view with none saved: a copy of the frontend's DEFAULT_FIELDS
# (frontend/src/lib/fieldDefaults.js; pinned by tests), incl. the locked NYA date columns.
DEFAULT_FIELDS: tuple[dict, ...] = (
    {"key": "customIdentifier", "label": "RFI#", "order": 1, "enabled": True, "type": "string"},
    {"key": "title", "label": "Title", "order": 2, "enabled": True, "type": "string"},
    {"key": "question", "label": "Question", "order": 3, "enabled": True, "type": "string"},
    {"key": "receivedByNyaAt", "label": "Received by NYA", "order": 4, "enabled": True,
     "type": "datetime"},
    # the two due dates side by side: ours (Received by NYA + the review time) and ACC's
    {"key": "nyaReviewDue", "label": "NYA due (calculated)", "order": 5, "enabled": True,
     "type": "date"},
    {"key": "dueDate", "label": "Due (ACC)", "order": 6, "enabled": True, "type": "date"},
    {"key": "respondedByNyaAt", "label": "Responded by NYA", "order": 7, "enabled": True,
     "type": "datetime"},
    {"key": "status", "label": "Status", "order": 8, "enabled": True, "type": "string"},
)


def _field_meta(key: str, catalog) -> tuple[str, str]:
    """(label, type) for `key` as the field list shows it: the catalog's name, else the
    built-in's, else the neutral "Unnamed field" (an id is never a label)."""
    f = catalog.field(key) if catalog is not None else None
    b = _BUILTINS.get(key)
    name = (f.name if f is not None else None) or (b["name"] if b else None) or UNNAMED_FIELD
    type_ = (f.type if f is not None else None) or (b["type"] if b else None) or "string"
    return name, type_


def _is_label(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not _UUID.match(value.strip())


# Built-in column names retired by the two due dates (2.7.0), per kind: a saved label equal to
# one is the old default name, never one someone typed. Read as the current name
# (`view_columns`, frontend `fieldCatalog.resolveColumns`) and rewritten by
# `conditions_cli add-due-columns`. Mirrored in frontend/src/lib/fieldCatalog.js.
RETIRED_LABELS: dict[str, dict[tuple[str, str], str]] = {
    "rfi": {("dueDate", "Due (per ACC)"): "Due (ACC)",
            ("nyaReviewDue", "NYA review due"): "NYA due (calculated)"},
    "submittal": {("nyaReviewDue", "NYA review due (business days)"): "NYA due (calculated)",
                  ("dueDate", "Due date"): "Submittal due date"},
}


def current_label(kind: str, key: str, label: object) -> str | None:
    """The current built-in name when `label` is a retired default name of `key` (in
    `kind`), else None (a typed label stays)."""
    if not isinstance(label, str):
        return None
    return RETIRED_LABELS.get(kind, {}).get((key, label.strip()))


def view_columns(fields: object, catalog=None, kind: str = "rfi") -> list[dict]:
    """ConfigTab's `{key, type, label, order, enabled}` column objects from a saved `fields`
    list (also view `columns`), normalised as views store them (`normalize_view_columns`:
    in order, renumbered, one per key, junk skipped, plain keys enabled), with a missing label
    / type (or a raw id as the label) from `catalog` / the built-ins, and a retired default
    name (`RETIRED_LABELS` of `kind`) as the current one."""
    out = []
    for col in normalize_view_columns(fields):
        label, type_ = _field_meta(col["key"], catalog)
        saved = col.get("label")
        saved = current_label(kind, col["key"], saved) or saved
        out.append({"key": col["key"], "type": col.get("type") or type_,
                    "label": saved if _is_label(saved) else label,
                    "order": col["order"], "enabled": col["enabled"],
                    **({"category": col["category"]} if "category" in col else {})})
    return out


def column_keys(columns: object) -> list[str]:
    """The enabled column keys in order (what a table shows)."""
    return [c["key"] for c in view_columns(columns) if c["enabled"]]


def starter_columns(catalog=None) -> list[dict]:
    """The columns of a starter view: the defaults, which list both NYA date columns."""
    return view_columns([dict(f) for f in DEFAULT_FIELDS], catalog)


# ---------------------------------------------------------------- starter views

def increment_views(tag_set: dict, increment_key: str | None, columns: list[dict],
                    names: list[str] | None = None, *, append: bool = False) -> list[dict]:
    """One shared view per value of `tag_set`, named "{word} {n}" or by `names` (one per
    value, in order: the admin's phase names), generated ids (never a fixed `inc-N`: old
    decisions and visits outlive a deleted view), an empty filter (membership comes only from
    the base filter, so a later rebuild of the rule is complete). `append`: no position (each
    goes after the project's last shared view), else positions from 0."""
    word = tag_set["word"]
    values = list(_values(tag_set))
    if names is not None and len(names) != len(values):
        raise ValueError("one name per phase")
    out = []
    for i, n in enumerate(values):
        name = names[i] if names is not None else f"{word} {n}"
        view = {"id": new_view_id(name), "name": name, "visibility": "shared",
                "filter": _cond({"all": []}),
                "base_filter": increment_base_filter(n, increment_key, tag_set),
                "query": "", "columns": [dict(c) for c in columns]}
        if not append:
            view["position"] = i
        out.append(view)
    return out


def all_rfis_view(columns: list[dict], position: int = 0) -> dict:
    """The "All RFIs" view: every RFI NYA took part in (empty filter, no review rules)."""
    return {"id": new_view_id(ALL_RFIS), "name": ALL_RFIS, "visibility": "shared",
            "filter": _cond({"all": []}), "base_filter": None, "query": "",
            "columns": [dict(c) for c in columns], "position": position}


def all_submittals_view(columns: list[dict], position: int = 0) -> dict:
    """The "All submittals" view: every submittal NYA took part in (empty filter, no review
    half: plain rows, no Accept / Reject). The entry point the enable route creates."""
    return {"id": new_view_id(ALL_SUBMITTALS), "name": ALL_SUBMITTALS, "visibility": "shared",
            "filter": _cond({"all": []}, kind="submittal"), "base_filter": None, "query": "",
            "columns": [dict(c) for c in columns], "position": position}


# ---------------------------------------------------------------- starter helpers

_SLUG = re.compile(r"[^a-z0-9]+")
# Generic typos of the word INC (the UCSF list, editable in Tags; spec Q5 default).
INC_MISSPELLINGS = ("Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC")


def tag_set_slug(word: str) -> str:
    """The id the UI gives a new tag set (`assignTagSetIds`): lowercase, non `[a-z0-9]` runs
    to '-', trimmed, 30 characters, "tags" when nothing is left."""
    return _SLUG.sub("-", str(word or "").lower()).strip("-")[:30].strip("-") or "tags"


def inline_tag_set(word: str, lo: int, hi: int) -> dict:
    """The tag set the increments starter saves from `{word, from, to}`: id = the word's slug,
    name "Increment" and the INC typos for the word INC, else the word and no typos."""
    word = str(word or "").strip()
    inc = word.casefold() == "inc"
    return {"id": tag_set_slug(word), "name": "Increment" if inc else word, "word": word,
            "values": {"from": lo, "to": hi},
            "misspellings": list(INC_MISSPELLINGS) if inc else []}


def fits_increment_field(tag_set: dict) -> bool:
    """Whether the rule with the Increment field holds every value of `tag_set`."""
    return len(_values(tag_set)) <= max_increment_values(True)


def _review_tags(base: dict) -> set:
    """The tag set ids a stored base filter's review rule names (a cheap pre-check)."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            if node.get("op") == "has_tag":
                found.add(node.get("tag"))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(base.get("review"))
    return found


def preset_increment(view: dict, tag_sets: list[dict]) -> tuple[dict, int] | None:
    """(tag set, n) when `view` is an increment starter view still on the rule without the
    Increment field: shared, an empty filter and a base filter exactly
    `increment_base_filter(n, None, tag set)` for some value n of one of `tag_sets` (a
    hand-edited rule is never matched). Recognised by the rule, never by the view's name (the
    admin may have named the phase). Else None."""
    if view.get("visibility") != "shared" or view.get("filter") != EMPTY_FILTER:
        return None
    base = view.get("base_filter")
    if not isinstance(base, dict):
        return None
    if is_label_rule(base):  # a stored preset: type + title = the rule without the field
        try:
            rule = LabelRule.from_json(base)
        except LabelRuleError:
            return None
        if rule.where != ("type", "title"):
            return None
        ts = next((t for t in tag_sets if isinstance(t, dict)
                   and t.get("id") == rule.tag_set), None)
        try:
            return (ts, rule.value) if ts is not None and rule.value in _values(ts) else None
        except (KeyError, TypeError, ValueError):
            return None
    named = _review_tags(base)
    for ts in tag_sets:
        if ts.get("id") not in named:
            continue
        for n in _values(ts):
            try:
                if base == increment_base_filter(n, None, ts):
                    return ts, n
            except ValueError:
                break  # wider than any rule holds: no starter view was built from it
    return None


# ---------------------------------------------------------------- label rules
#
# A label rule is the increment rule as a small stored preset (plan
# docs/superpowers/plans/2026-12-08-edit-views-simplify.md, 3.1):
#   {"preset": "label", "v": 1, "tagSet": "inc", "value": 3, "where": ["field", "type", "title"]}
# The user picks one value of a tag set and the places it may appear; the conflict logic is
# built in and evaluated natively (`compile_label`) by comparing places directly, never value
# by value. `expand_label` writes it back as condition data (the shadow, `presets expand`,
# "Edit as custom conditions"); `match_label` recognises a stored expansion.
#
# Places in fixed priority (Q-C, 2026-12-08): the label field, then the type, then the title.
# RFIs, for value n, over the ticked places in that order:
# - the reference = the first ticked place that carries any label (a tag of the set);
# - Listed (include) when the reference names n and every other ticked place that carries a
#   label shares one with the reference;
# - else Needs review when a ticked place names n, or the question names n and is not settled
#   (Q-D: built in for every project): settled = the title is ticked and its clean tag shares
#   a value with a ticked place other than the title (field / type).
# Misspelled tags count as mentions everywhere (a dropdown's options only when clean, as the
# engine reads them). Submittals: the title is the only place (`where` == ["title"]): Listed on
# a clean tag for n in the title, Needs review on any tag for n in the title, or one in the
# description / spec title (`submittal_increment_base_filter`).

LABEL_PRESET = "label"
LABEL_RULE_VERSION = 1
LABEL_PLACES = ("field", "type", "title")
SUBMITTAL_LABEL_WHERE = ("title",)
_LABEL_KEYS = frozenset({"preset", "v", "tagSet", "value", "where"})
# optional: the label field's catalog key, stamped when the rule is saved with the field ticked
# (a renamed or duplicated "Increment" field never changes what a stored rule means)
_LABEL_FIELD_KEY = "fieldKey"
_PLACE_KEYS = {"type": TYPE, "title": TITLE}  # "field": the tag set's label field key


class LabelRuleError(ValueError):
    """A label rule that can't be used: `code` for the API (always a 400), plain message."""

    status = 400

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _bad(message: str) -> LabelRuleError:
    return LabelRuleError("invalid_label_rule", message)


@dataclass(frozen=True)
class LabelRule:
    tag_set: str
    value: int
    where: tuple[str, ...]  # a non-empty subset of LABEL_PLACES, in that order
    field_key: str | None = None  # the label field's key (only with "field" in `where`)

    @classmethod
    def from_json(cls, obj) -> LabelRule:
        """The validated shape (exact keys, `where` in priority order, no repeats); the tag
        set and the value's range are checked against a context by `check`."""
        if not isinstance(obj, dict) or set(obj) - {_LABEL_FIELD_KEY} != _LABEL_KEYS:
            raise _bad("A label rule needs exactly preset, v, tagSet, value and where")
        if obj["preset"] != LABEL_PRESET or isinstance(obj["v"], bool) \
                or obj["v"] != LABEL_RULE_VERSION:
            raise _bad("Unknown rule preset or version")
        tag = obj["tagSet"]
        if not isinstance(tag, str) or not tag.strip():
            raise _bad("A label rule needs a tag set")
        value = obj["value"]
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise _bad("The label must be a whole number")
        where = obj["where"]
        if not isinstance(where, list) or not where:
            raise _bad("Pick at least one place where the label may appear")
        if not all(isinstance(p, str) and p in LABEL_PLACES for p in where):
            raise _bad("Unknown place for the label")
        if len(set(where)) != len(where):
            raise _bad("A place is listed twice")
        if list(where) != [p for p in LABEL_PLACES if p in where]:
            raise _bad("Places must be in the order label field, type, title")
        field_key = obj.get(_LABEL_FIELD_KEY)
        if _LABEL_FIELD_KEY in obj and (not isinstance(field_key, str) or not field_key.strip()):
            raise _bad("The label field key must be a field key")
        if field_key is not None and "field" not in where:
            field_key = None  # the field unticked: its key no longer applies
        return cls(tag_set=tag, value=value, where=tuple(where), field_key=field_key)

    def to_json(self) -> dict:
        out = {"preset": LABEL_PRESET, "v": LABEL_RULE_VERSION, "tagSet": self.tag_set,
               "value": self.value, "where": list(self.where)}
        if self.field_key is not None and "field" in self.where:
            out[_LABEL_FIELD_KEY] = self.field_key
        return out

    def with_field_key(self, key: str | None) -> LabelRule:
        """This rule with the label field's key stamped (the field ticked and no key yet)."""
        if "field" not in self.where or self.field_key is not None or key is None:
            return self
        return LabelRule(self.tag_set, self.value, self.where, key)

    def check(self, ctx: ConditionContext) -> TagSet:
        """The rule's tag set in `ctx`; LabelRuleError when the tag set is gone, the value is
        outside its range, or the places don't fit the document kind."""
        if ctx.kind not in ("rfi", "submittal"):
            raise _bad("Label rules are for RFIs and submittals")
        ts = ctx.tag_sets.get(self.tag_set)
        if ts is None:
            raise LabelRuleError("unknown_tag_set", "This tag set no longer exists")
        if not ts.values_from <= self.value <= ts.values_to:
            raise LabelRuleError("label_out_of_range", f"{ts.name} has no value {self.value}")
        if ctx.kind == "submittal" and self.where != SUBMITTAL_LABEL_WHERE:
            raise _bad("Submittal labels are read from the title only")
        return ts


def is_label_rule(base) -> bool:
    """Whether a stored `base_filter` is a label preset (else `{include, review}` or None)."""
    return isinstance(base, dict) and base.get("preset") == LABEL_PRESET


# Readers of a stored `base_filter` other than the compiler go through these (never through
# `base["include"]` / `base["review"]`: a label preset has neither; `tests/test_label_wiring.py`
# greps for it).

def base_conditions(base) -> list[dict]:
    """The raw condition halves of a stored base filter (include, review; a label preset or
    None has none)."""
    if not isinstance(base, dict) or is_label_rule(base):
        return []
    return [c for c in (base.get("include"), base.get("review")) if isinstance(c, dict)]


def base_has_review(base) -> bool:
    """Whether a stored base filter can send items to Needs review (a label preset always
    can: a conflict or a question-only mention)."""
    if is_label_rule(base):
        return True
    return isinstance(base, dict) and base.get("review") is not None


def base_tag_set_ids(base) -> set[str]:
    """Tag set ids a label preset names (raw halves: `referenced_tag_sets` over
    `base_conditions`)."""
    if is_label_rule(base) and isinstance(base.get("tagSet"), str):
        return {base["tagSet"]}
    return set()


_WHERE_WORDS = {"type": "the type", "title": "the title"}


def _join_or(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " or " + parts[-1]


def describe_label(rule, ctx: ConditionContext, field_name: str | None = None) -> str:
    """The plain-words sentence of a label rule (names only, never ids): what it lists and
    what goes to Needs review. LabelRuleError when the rule can't be used."""
    rule = _rule(rule)
    ts = rule.check(ctx)
    label = f"{ts.word} {rule.value}".strip()
    if ctx.kind == "submittal":
        return (f"Submittals labelled {label} in the title. Submittals where the label is "
                f"misspelled, or that mention {label} only in the description or spec title, "
                "go to Needs review.")
    if field_name is None and "field" in rule.where and ctx.catalog is not None:
        from backend.named_fields import increment_field  # lazy, as the engine reads it
        key = increment_field(ctx.catalog).key
        found = ctx.catalog.field(key) if key is not None else None
        field_name = found.label if found is not None else None
    places = [(f"{field_name} (the label field)" if field_name else "the label field")
              if p == "field" else _WHERE_WORDS[p] for p in rule.where]
    review = (f"RFIs where these disagree, or that mention {label} only in the question,"
              if len(places) > 1 else f"RFIs that mention {label} only in the question")
    return f"RFIs labelled {label} in {_join_or(places)}. {review} go to Needs review."


def _rule(rule) -> LabelRule:
    return rule if isinstance(rule, LabelRule) else LabelRule.from_json(rule)


def _place_keys(rule: LabelRule, field_key: str | None) -> list[str | None]:
    """The data keys of the ticked places, in priority order (None: the field is unknown)."""
    return [field_key if p == "field" else _PLACE_KEYS[p] for p in rule.where]


def _values_of(findings) -> frozenset[int]:
    return frozenset(v for f in findings for v in f.values)


def _clean_values_of(findings) -> frozenset[int]:
    return frozenset(v for f in findings if f.kind == "clean" for v in f.values)


@dataclass(frozen=True)
class LabelResult:
    bucket: str | None  # "include" | "review" | None
    signature: str


class CompiledLabel:
    """A label rule ready to evaluate: `bucket` / `signature` as `engine.CompiledBase` (the
    same tag findings and the same evidence signature as the expanded rule)."""

    def __init__(self, rule: LabelRule, ctx: ConditionContext, field_key: str | None):
        from backend.conditions.engine import _Tags  # lazy: the engine will import this module
        ts = rule.check(ctx)
        self.rule, self.kind, self.tag_set = rule, ctx.kind, ts
        memo: dict = {}

        def tags(key):
            k = kind_of(key, ctx.catalog) if key is not None else None
            return None if k is None else _Tags(key, k, ts, ctx, memo)

        if ctx.kind == "submittal":
            keys = [SUB_TITLE, SUB_DESCRIPTION, SUB_SPEC_TITLE]
        else:
            keys = [*_place_keys(rule, field_key), QUESTION]
        self._tags = [(key, tags(key)) for key in keys]
        # the fields whose findings make the signature (a key with no data kind has none)
        self._signed = [(key, t) for key, t in self._tags if t is not None]
        self.reads = frozenset(key for key in keys if key is not None)

    def _found(self, data: dict) -> list:
        return [t(data) if t is not None else () for _key, t in self._tags]

    def bucket(self, data: dict) -> str | None:
        n = self.rule.value
        found = self._found(data)
        if self.kind == "submittal":
            title, description, spec_title = found
            if n in _clean_values_of(title):
                return "include"
            if n in _values_of(title) or n in _values_of(description) \
                    or n in _values_of(spec_title):
                return "review"
            return None
        *places, question = found
        vals = [_values_of(f) for f in places]
        ref = next((i for i, v in enumerate(vals) if v), None)
        if ref is not None and n in vals[ref] and all(
                not v or v & vals[ref] for i, v in enumerate(vals) if i != ref):
            return "include"
        if any(n in v for v in vals):
            return "review"
        if n in _values_of(question) and not self._settled(places, vals):
            return "review"
        return None

    def _settled(self, places: list, vals: list) -> bool:
        """A question-only mention is settled when the title (ticked) has a clean tag sharing
        a value with a ticked place other than the title."""
        if "title" not in self.rule.where:
            return False
        t = self.rule.where.index("title")
        clean = _clean_values_of(places[t])
        return bool(clean) and any(clean & v for i, v in enumerate(vals) if i != t)

    def signature(self, data: dict) -> str:
        """`engine._signature` over the rule's tag fields (the ticked places + the question;
        submittals: title, description, spec title): the parsed findings, not the range."""
        from backend.conditions.engine import SIGNATURE_VERSION
        tagged = [[key, self.tag_set.id, findings_key(t(data))] for key, t in self._signed]
        payload = [SIGNATURE_VERSION, sorted(tagged), []]
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def evaluate(self, data: dict) -> LabelResult:
        return LabelResult(self.bucket(data), self.signature(data))


def compile_label(rule, ctx: ConditionContext, field_key: str | None = None) -> CompiledLabel:
    """Compile a label rule (`LabelRule` or its JSON) once for `ctx`. `field_key` = the tag
    set's label field (None, or a key the catalog doesn't know: the field carries no label,
    as the expanded rule reads an unknown key). LabelRuleError when the rule can't be used."""
    return CompiledLabel(_rule(rule), ctx, field_key)


def evaluate_label(rule, data: dict, ctx: ConditionContext,
                   field_key: str | None = None) -> LabelResult:
    """One item's bucket ("include" / "review" / None) and evidence signature (compile once
    with `compile_label` for many items)."""
    return compile_label(rule, ctx, field_key).evaluate(data)


def _leaf_count(node) -> int:
    for k in ("all", "any", "none"):
        if k in node:
            return sum(_leaf_count(c) for c in node[k])
    return 1


def _general_label_filter(n: int, keys: list[str], tag_set: dict) -> dict:
    """The condition data of a label rule on RFI places `keys` (priority order) for the tick
    sets today's builder doesn't cover; same meaning as `CompiledLabel.bucket`."""
    tag = lambda *a: tag_leaf(tag_set, *a)  # noqa: E731
    branches = []
    for i, ref in enumerate(keys):
        parts = [tag(k, "none") for k in keys[:i]] + [tag(ref, "any", n)]
        parts += [{"any": [tag(k, "none"), *shares(tag_set, k, ref)]} for k in keys[i + 1:]]
        branches.append({"all": parts})
    review = [tag(k, "any", n) for k in keys]
    question = tag(QUESTION, "any", n)
    refs = [k for k in keys if k != TITLE]
    if TITLE in keys and refs:
        settled = [{"all": [tag(TITLE, "clean", m), tag(ref, "any", m)]}
                   for m in _values(tag_set) for ref in refs]
        review.append({"all": [question, {"none": settled}]})
    else:
        review.append(question)
    out = {"include": _cond({"any": branches}), "review": _cond({"any": review})}
    if max(_leaf_count(out[h]["root"]) for h in out) > MAX_LEAVES:
        raise LabelRuleError("too_many_labels",
                             f"{len(_values(tag_set))} values don't fit in one view rule")
    return out


def expand_label(rule, ctx: ConditionContext, field_key: str | None = None) -> dict:
    """The label rule as condition data (`{include, review}`), byte-identical to today's
    builders for the stored shapes: field + type + title = `increment_base_filter(n, key)`,
    type + title = `increment_base_filter(n, None)`, submittals =
    `submittal_increment_base_filter(n)`; other tick sets get the same meaning spelled out.
    LabelRuleError when the rule can't be used, the field is ticked without a `field_key`,
    or the range is too wide for one condition."""
    rule = _rule(rule)
    ts = rule.check(ctx).to_json()
    if ctx.kind == "submittal":
        return submittal_increment_base_filter(rule.value, ts)
    if "field" in rule.where and field_key is None:
        raise LabelRuleError("label_field_missing", "Label field not found")
    if rule.where in (LABEL_PLACES, ("type", "title")):
        key = field_key if rule.where == LABEL_PLACES else None
        try:
            return increment_base_filter(rule.value, key, ts)
        except ValueError as e:
            raise LabelRuleError("too_many_labels", str(e)) from None
    return _general_label_filter(rule.value, _place_keys(rule, field_key), ts)


def match_label(base_filter, tag_sets: list[dict], field_key: str | None,
                kind: str = "rfi") -> dict | None:
    """The label rule (JSON) whose expansion `base_filter` is exactly (setup-built views:
    field + type + title with `field_key`, type + title, or the submittal rule), else None
    (a hand-edited rule, even one changed label, stays custom)."""
    if not isinstance(base_filter, dict) or set(base_filter) != {"include", "review"}:
        return None
    named = _review_tags(base_filter)
    for ts in tag_sets:
        if not isinstance(ts, dict) or ts.get("id") not in named:
            continue
        try:
            values = _values(ts)
        except (KeyError, TypeError, ValueError):
            continue
        if kind == "submittal":
            shapes = [(SUBMITTAL_LABEL_WHERE, submittal_increment_base_filter)]
        else:
            shapes = [(("type", "title"), lambda n, t: increment_base_filter(n, None, t))]
            if field_key is not None:
                shapes.insert(0, (LABEL_PLACES,
                                  lambda n, t: increment_base_filter(n, field_key, t)))
        for n in values:
            for where, build in shapes:
                try:
                    if base_filter == build(n, ts):
                        return LabelRule(ts["id"], n, where,
                                         field_key if "field" in where else None).to_json()
                except ValueError:
                    continue  # wider than any built rule holds
    return None
