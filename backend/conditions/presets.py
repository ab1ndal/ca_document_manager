"""Starter view presets (pure, no I/O): the increment rule as condition data for any tag set,
the "All RFIs" view and the column helpers every view listing uses.

The increment rule is "a doubt only on a mismatch" (CLAUDE.md "Increments"): an RFI is listed
in every increment its type, Increment field or title names, and needs review only when they
disagree or the question alone mentions it. The UCSF views (written by the retired legacy
migration with the `inc` 1-6 tag set) hold this rule as stored data; tests pin it against the
frozen legacy oracle (`tests/data/legacy_oracle.json`).
"""
from __future__ import annotations

import re

from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.conditions.model import MAX_LEAVES
from backend.fields import _UUID, UNNAMED_FIELD
from backend.store import new_view_id, normalize_view_columns

__all__ = ["DEFAULT_FIELDS", "EMPTY_FILTER", "MAX_INCREMENT_VALUES", "TOO_MANY_INCREMENTS",
           "all_rfis_view", "column_keys", "increment_base_filter", "increment_views",
           "max_increment_values", "starter_columns", "submittal_increment_base_filter",
           "submittal_increment_view", "too_many_increments", "view_columns"]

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
    {"key": "respondedByNyaAt", "label": "Responded by NYA", "order": 5, "enabled": True,
     "type": "datetime"},
    {"key": "dueDate", "label": "Due (per ACC)", "order": 6, "enabled": True, "type": "date"},
    {"key": "status", "label": "Status", "order": 7, "enabled": True, "type": "string"},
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


def view_columns(fields: object, catalog=None) -> list[dict]:
    """ConfigTab's `{key, type, label, order, enabled}` column objects from a saved `fields`
    list (also view `columns`), normalised as views store them (`normalize_view_columns`:
    in order, renumbered, one per key, junk skipped, plain keys enabled), with a missing label
    / type (or a raw id as the label) from `catalog` / the built-ins."""
    out = []
    for col in normalize_view_columns(fields):
        label, type_ = _field_meta(col["key"], catalog)
        out.append({"key": col["key"], "type": col.get("type") or type_,
                    "label": col["label"] if _is_label(col.get("label")) else label,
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
