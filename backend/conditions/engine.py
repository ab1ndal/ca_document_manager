"""The condition engine (pure, no I/O): compile a condition once per request into nested
closures, then evaluate stored RFI data cheaply.

Reuses the model (`parse`, `validate`, `kind_of`), the tag parser (`find`, `find_labels`,
`findings_key`) and the field accessors (`raw_values`, `date_values`, ...); operator semantics
are spec §Operators.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from backend.activity import _mentions
from backend.conditions import fields as F
from backend.conditions.model import (_UNREADABLE, CONNECTION_REF, NYA_REF, CompileError,
                                      ConditionContext, Leaf, Node, _describe_leaf, _field_name,
                                      kind_of, parse, validate)
from backend.nya_parties import ENTRY_DAY
from backend.conditions.tags import Finding, find, find_labels, findings_key, normalize
from backend.rfi_rules import is_terminal

__all__ = ["SIGNATURE_VERSION", "Compiled", "CompiledBase", "CompiledLabelBase", "compile",
           "compile_base", "search_hint"]

log = logging.getLogger(__name__)

SIGNATURE_VERSION = 1

Predicate = Callable[[dict], bool]
_TIME_KEYS = frozenset({F.DAYS_OPEN_KEY, F.RECEIVED_KEY})


# ---------------------------------------------------------------- leaves

# "no data seen yet" of the last-data memos: matches no argument, not even None
_NOTHING = object()


class _Tags:
    """Tag findings of one field for a leaf, memoised per compile (shared by every leaf and by
    the include / review halves of a base filter) per (tag set, text)."""

    def __init__(self, key: str, kind: str, tagset, ctx: ConditionContext, memo: dict):
        self.key, self.tagset, self.ctx, self.memo = key, tagset, ctx, memo
        self.dropdown = kind != "text"
        # the findings of the RFI data evaluated last: one RFI's include / review tests,
        # explanation and signature all ask for them (held with the data object, so an
        # identity match is that very object; swapped as one tuple: thread safe)
        self._last: tuple = (_NOTHING, None)

    def __call__(self, data: dict) -> list[Finding]:
        last = self._last
        if last[0] is data:
            return last[1]
        found = self._findings(data)
        self._last = (data, found)
        return found

    def _findings(self, data: dict) -> list[Finding]:
        if self.dropdown:
            labels = F.option_labels_for(data, self.key, self.ctx.catalog,
                                         memo=self.memo.setdefault(("labels", self.key), {}),
                                         kind=self.ctx.kind)
            return [f for label in labels for f in self._find(label, clean_only=True)]
        # Keyed by the stored text (`find` normalises on a miss), so a hit costs no
        # normalisation; same result as `find` over `F.text_values`.
        return [f for v in F.raw_values(data, self.key, kind=self.ctx.kind)
                if not isinstance(v, (dict, list))
                for f in self._find(v)]

    def _find(self, text, clean_only: bool = False) -> tuple[Finding, ...]:
        k = (self.tagset.id, clean_only, text)
        hit = self.memo.get(k)
        if hit is None:
            hit = tuple(find_labels((text,), self.tagset) if clean_only
                        else find(text, self.tagset))
            self.memo[k] = hit
        return hit


@dataclass
class _LeafEval:
    leaf: Leaf
    kind: str | None
    test: Predicate
    text: str                     # plain-language description (explain "reason")
    name: str                     # field name (explain "matchedBy")
    tags: _Tags | None            # has_tag leaves only
    wanted: frozenset[int]        # has_tag values

    def tag_hits(self, data: dict) -> list[Finding]:
        """Findings that made a clean / any has_tag leaf true."""
        if self.tags is None or self.leaf.match not in ("clean", "any"):
            return []
        return [f for f in self.tags(data) if f.values & self.wanted
                and (self.leaf.match == "any" or f.kind == "clean")]


def _false(_data: dict) -> bool:
    return False


def _option_value(value) -> str | None:
    """A stored option / location value as text (locations may be `{id, name}`)."""
    if isinstance(value, dict):
        return value.get("id")
    return value


def _true(_data: dict) -> bool:
    return True


def _leaf_test(leaf: Leaf, kind: str | None, ctx: ConditionContext,
               tags: _Tags | None, people_match: str = "ids") -> Predicate:
    key, op, catalog = leaf.field, leaf.op, ctx.catalog
    ik = ctx.kind  # the document kind (`F.raw_values` reads its keys)
    if kind is None:
        # A field the catalog doesn't know holds no data: "has no tag" and "is empty" hold,
        # every other test fails (else a project without, say, the Increment field would
        # send every INC mention to Needs review).
        if (op == "has_tag" and leaf.match == "none") or op == "is_empty":
            return _true
        return _false

    if op == "has_tag":
        wanted = frozenset(leaf.values)
        match = leaf.match
        if match == "clean":
            return lambda d: any(f.kind == "clean" and f.values & wanted for f in tags(d))
        if match == "any":
            return lambda d: any(f.values & wanted for f in tags(d))
        if match == "other":
            def other(d):
                found = tags(d)
                return bool(found) and not any(f.values & wanted for f in found)
            return other
        if match == "none":
            return lambda d: not tags(d)
        raise AssertionError(f"has_tag match {match!r}")  # validate rejects it

    if kind == "people":
        if op == "is_empty":
            return lambda d: not F.person_ids(F.raw_values(d, key, kind=ik))
        if op != "in":
            raise AssertionError(op)  # validate rejects it
        ids = set()
        nya = None  # the typed "What counts as NYA" part (`{"ref": "nya"}` with a document)
        for v in leaf.values:
            if v == CONNECTION_REF or v == NYA_REF:
                # the connection keeps its untyped matching (today's rule, byte for byte)
                if ctx.connection_user_id:
                    ids.add(ctx.connection_user_id)
                if v == NYA_REF and ctx.nya is not None:
                    nya = ctx.nya
            else:
                ids.add(v["person"])
        nested = people_match == "mentions"
        if nested:  # activity-history semantics (`activity._mentions`)
            def legacy(d):
                return any(_mentions(v, i) for v in F.raw_values(d, key, kind=ik) for i in ids)
        else:
            def legacy(d):
                return not ids.isdisjoint(F.person_ids(F.raw_values(d, key, kind=ik)))
        if nya is None:
            return legacy if ids else _false
        today = ctx.now_pt.date()

        def typed(d):
            if ids and legacy(d):
                return True
            day = ENTRY_DAY.get() or today
            return nya.matches(F.raw_values(d, key, kind=ik), day, nested=nested)
        return typed

    if kind == "date":
        return _date_test(leaf, ctx)

    if kind == "number":
        n = leaf.value
        if key == F.DAYS_OPEN_KEY:
            def numbers(d):
                x = F.days_open(d, ctx)
                return () if x is None else (x,)
        else:
            def numbers(d):
                return [v for v in F.raw_values(d, key, kind=ik)
                        if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if op == "more_than":
            return lambda d: any(x > n for x in numbers(d))
        if op == "at_most":
            return lambda d: any(x <= n for x in numbers(d))
        raise AssertionError(op)  # validate rejects it

    if op == "has_value":
        return lambda d: bool(F.raw_values(d, key, kind=ik))
    if op == "is_empty":
        return lambda d: not F.raw_values(d, key, kind=ik)

    if op == "contains":
        phrases = tuple(normalize(p).casefold() for p in leaf.values)
        return lambda d: any(p in t.casefold() for t in F.text_values(d, key, kind=ik)
                             for p in phrases)

    if op == "in":
        if kind == "status":
            wanted_status = frozenset(leaf.values)
            return lambda d: any(v in wanted_status for v in F.raw_values(d, key, kind=ik))
        field = catalog.field(key)
        if field is None:
            return _false
        ids = tuple(leaf.values)
        return lambda d: any(field.matches_option(oid, _option_value(v))
                             for v in F.raw_values(d, key, kind=ik) for oid in ids)

    raise AssertionError(op)  # validate rejects every other op


def _date_test(leaf: Leaf, ctx: ConditionContext) -> Predicate:
    key, op, catalog = leaf.field, leaf.op, ctx.catalog
    today = F.today(ctx)
    ik = ctx.kind

    def dates(d):
        return F.date_values(d, key, catalog, kind=ik)

    if op == "is_empty":
        return lambda d: not dates(d)
    if op == "overdue":  # never for an item that has ended (closed, void, rejected)
        ended = _ended(ik)
        if key == NYA_DUE_KEY:  # ours: also ended once NYA answered (as the dashboard counts)
            answered = _nya_answered(ik)
            return lambda d: (not ended(d) and not answered(d)
                              and any(x < today for x in dates(d)))
        return lambda d: not ended(d) and any(x < today for x in dates(d))
    if op in ("before", "after"):
        day = date.fromisoformat(leaf.value)
        if op == "before":
            return lambda d: any(x < day for x in dates(d))
        return lambda d: any(x > day for x in dates(d))
    if op == "within_next_days":
        lo, hi = today, today + timedelta(days=leaf.value)
        return lambda d: any(lo <= x <= hi for x in dates(d))
    if op == "within_last_days":
        lo, hi = today - timedelta(days=leaf.value), today
        return lambda d: any(lo <= x <= hi for x in dates(d))
    if op == "more_than_days_ago":
        limit = today - timedelta(days=leaf.value)
        return lambda d: any(x < limit for x in dates(d))
    raise AssertionError(op)  # validate rejects every other op


NYA_DUE_KEY = "nyaReviewDue"
# RFIs: put on the data next to `nyaReviewDue` by the view (`ViewService.highlight_data`):
# True while the RFI is "With NYA now" and awaiting NYA (`nya_ball.ball_state`, the dashboard's
# and the "Engr" tally's gate); missing = not awaiting.
NYA_AWAITING_KEY = "_nyaAwaiting"


def _nya_answered(kind: str) -> Predicate:
    """Has NYA answered for "NYA due (calculated)" (its "is overdue" no longer holds)? RFIs:
    not awaiting NYA (`NYA_AWAITING_KEY`); submittals: the revision has "Responded by NYA"."""
    if kind == "rfi":
        return lambda d: not d.get(NYA_AWAITING_KEY, False)
    return lambda d: bool(d.get("respondedByNyaAt"))


def _ended(kind: str) -> Predicate:
    """Has the item ended (RFI: closed / void / rejected; submittal: closed / void)?"""
    if kind == "rfi":
        return lambda d: is_terminal(d.get("status"))
    from backend.item_kinds import spec
    terminal = spec(kind).rules.terminal_states
    return lambda d: d.get("state") in terminal


def _remember_last(test: Predicate) -> Predicate:
    """`test`, remembering its answer for the data object it saw last: an RFI's bucket,
    explanation and signature evaluate the same leaves on the same data one after another.
    (The data object is held with its answer, so an identity match is that very object;
    the pair is swapped as one tuple, so concurrent callers never mix answers.)"""
    last: list[tuple] = [(_NOTHING, False)]

    def remembered(d: dict) -> bool:
        hit = last[0]
        if hit[0] is d:
            return hit[1]
        got = test(d)
        last[0] = (d, got)
        return got
    return remembered


def _compile_leaf(leaf: Leaf, ctx: ConditionContext, memo: dict,
                  people_match: str = "ids") -> _LeafEval:
    kind = kind_of(leaf.field, ctx.catalog)
    tags = None
    if leaf.op == "has_tag" and kind is not None:
        # one per (field, tag set) per compile: every leaf on it shares its findings
        tk = ("tags", leaf.field, kind, leaf.tag)
        tags = memo.get(tk)
        if tags is None:
            tags = memo[tk] = _Tags(leaf.field, kind, ctx.tag_sets[leaf.tag], ctx, memo)
    wanted = frozenset(leaf.values) if leaf.op == "has_tag" else frozenset()
    return _LeafEval(leaf=leaf, kind=kind,
                     test=_remember_last(_leaf_test(leaf, kind, ctx, tags, people_match)),
                     text=_describe_leaf(leaf, ctx), name=_field_name(leaf.field, ctx.catalog),
                     tags=tags, wanted=wanted)


# ---------------------------------------------------------------- groups

@dataclass
class _GroupEval:
    op: str
    children: tuple
    test: Predicate


def _build(node: Node, ctx: ConditionContext, memo: dict, people_match: str = "ids"):
    if isinstance(node, Leaf):
        return _compile_leaf(node, ctx, memo, people_match)
    kids = tuple(_build(c, ctx, memo, people_match) for c in node.children)
    fns = tuple(k.test for k in kids)
    if len(fns) == 1 and node.op != "none":
        test = fns[0]
    elif node.op == "all":
        def test(d):
            return all(f(d) for f in fns)
    elif node.op == "any":
        def test(d):
            return any(f(d) for f in fns)
    else:
        def test(d):
            return not any(f(d) for f in fns)
    return _GroupEval(node.op, kids, _remember_last(test))


def _true_leaves(node, data: dict, out: list[_LeafEval]) -> None:
    """Leaves that hold and count towards the match: under true groups, never under `none`."""
    if isinstance(node, _LeafEval):
        if node.test(data):
            out.append(node)
    elif node.op != "none" and node.test(data):
        for child in node.children:
            _true_leaves(child, data, out)


# ---------------------------------------------------------------- signature

def _signature(evals: list[_LeafEval], data: dict, kind: str = "rfi") -> str:
    tagged: dict[tuple[str, str], list] = {}
    other: set[str] = set()
    for ev in evals:
        if ev.tags is not None:
            k = (ev.leaf.field, ev.leaf.tag)
            if k not in tagged:
                tagged[k] = [ev.leaf.field, ev.leaf.tag, findings_key(ev.tags(data))]
        elif ev.leaf.op != "has_tag":
            other.add(ev.leaf.field)
    payload = [SIGNATURE_VERSION, sorted(tagged.values()),
               sorted([key, sorted(repr(v) for v in F.raw_values(data, key, kind=kind))]
                      for key in other)]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- Compiled

class Compiled:
    """A compiled condition. Build with `compile`; `matches` is the hot path."""

    def __init__(self, root, evals: list[_LeafEval], kind: str = "rfi"):
        self._root = root
        self._evals = evals
        self.kind = kind
        self.matches: Predicate = root.test
        self.reads: frozenset[str] = frozenset(ev.leaf.field for ev in evals)
        self.time_dependent: bool = any(
            ev.kind == "date" or ev.leaf.field in _TIME_KEYS for ev in evals)

    def explain(self, data: dict) -> dict:
        """`matchedBy`: field names of matched clean/any tag leaves (`name~raw` when only
        misspelled findings matched); `reason`: the matched leaves' labels/descriptions."""
        hit: list[_LeafEval] = []
        _true_leaves(self._root, data, hit)
        by_field: dict[str, list[Finding]] = {}
        for ev in hit:
            findings = ev.tag_hits(data)
            if findings:
                by_field.setdefault(ev.name, []).extend(findings)
        matched = []
        for name, findings in by_field.items():
            typo_only = all(f.kind == "misspelled" for f in findings)
            matched.append(f"{name}~{findings[0].raw}" if typo_only else name)
        reason = dict.fromkeys(ev.text for ev in hit)
        return {"matchedBy": ", ".join(matched), "reason": "; ".join(reason)}

    def signature(self, data: dict) -> str:
        """Changes when a tag the condition looks for, or any other field it reads, changes;
        words outside tags don't count."""
        return _signature(self._evals, data, self.kind)


def _collect(node, out: list[_LeafEval]) -> list[_LeafEval]:
    if isinstance(node, _LeafEval):
        out.append(node)
    else:
        for child in node.children:
            _collect(child, out)
    return out


def _compile(cond, ctx: ConditionContext, memo: dict, *, require_leaf: bool = False,
             people_match: str = "ids") -> Compiled | CompileError:
    messages = validate(cond, ctx, require_leaf=require_leaf)
    if messages:
        return CompileError(tuple(messages))
    _kind, root = parse(cond)
    built = _build(root, ctx, memo, people_match)
    return Compiled(built, _collect(built, []), ctx.kind)


def compile(cond: dict, ctx: ConditionContext, *,  # noqa: A001
            people_match: Literal["ids", "mentions"] = "ids") -> Compiled | CompileError:
    """Parse, validate and build `cond` once; a `CompileError` (returned, never raised) when it
    can't be used. `people_match="mentions"` matches people leaves the way the activity log does
    (ids nested anywhere in the value, substring of plain text); used for received-by history."""
    return _compile(cond, ctx, {}, people_match=people_match)


# ---------------------------------------------------------------- base filters

@dataclass
class CompiledBase:
    include: Compiled
    review: Compiled | None

    def bucket(self, data: dict) -> Literal["include", "review"] | None:
        if self.include.matches(data):
            return "include"
        if self.review is not None and self.review.matches(data):
            return "review"
        return None

    def signature(self, data: dict) -> str:
        evals = self.include._evals + (self.review._evals if self.review is not None else [])
        return _signature(evals, data, self.include.kind)


def compile_base(base: dict, ctx: ConditionContext, view_id: str | None = None
                 ) -> CompiledBase | CompiledLabelBase | CompileError:
    """`base = {"include": cond, "review": cond | None}`; both need at least one rule. The two
    halves share one tag-findings memo. A label preset (`presets.is_label_rule`) compiles to
    `CompiledLabelBase`: this is the one entry point every reader of a stored `base_filter`
    uses. `view_id` only names the view in the label shadow's log."""
    from backend.conditions import presets  # lazy: presets imports this module lazily too
    if presets.is_label_rule(base):
        return _compile_label_base(base, ctx, view_id)
    if not isinstance(base, dict) or "include" not in base or not set(base) <= {
            "include", "review"}:
        return CompileError((_UNREADABLE,))
    memo: dict = {}
    include = _compile(base["include"], ctx, memo, require_leaf=True)
    review = None
    if base.get("review") is not None:
        review = _compile(base["review"], ctx, memo, require_leaf=True)
    errors = [c for c in (include, review) if isinstance(c, CompileError)]
    if errors:
        return CompileError(tuple(dict.fromkeys(m for e in errors for m in e.messages)))
    return CompiledBase(include, review)


# ---------------------------------------------------------------- label presets + shadow
#
# A stored label rule is evaluated natively (`presets.CompiledLabel`). For one release its
# expansion (`presets.expand_label`, today's stored condition data) runs beside it as a shadow:
# any bucket or signature difference logs a rate-limited WARNING `label_rule_mismatch` (ids
# only); results always come from the native evaluator. The expansion's halves also give the
# match explanations (`include` / `review`), so rows read exactly as before.

SHADOW_LOG_WINDOW_S = 300.0
SHADOW_LOG_PER_WINDOW = 5
_shadow_lock = threading.Lock()
_shadow_windows: dict[str, tuple[float, int]] = {}


def _shadow_may_log(view_id: str) -> bool:
    """At most SHADOW_LOG_PER_WINDOW mismatch lines per view per window."""
    now = time.monotonic()
    with _shadow_lock:
        start, n = _shadow_windows.get(view_id, (now, 0))
        if now - start >= SHADOW_LOG_WINDOW_S:
            start, n = now, 0
        _shadow_windows[view_id] = (start, n + 1)
        if len(_shadow_windows) > 1000:  # bounded: forget the oldest windows
            for k in sorted(_shadow_windows, key=lambda k: _shadow_windows[k][0])[:500]:
                _shadow_windows.pop(k, None)
        return n < SHADOW_LOG_PER_WINDOW


def _shadow_reset() -> None:
    """Tests: forget the rate-limit windows."""
    with _shadow_lock:
        _shadow_windows.clear()


class _NoExplain:
    """A half of a label rule without an expansion (too wide, or no label field): no per-leaf
    explanation."""

    def explain(self, data: dict) -> dict:
        return {}


_NO_EXPLAIN = _NoExplain()


class CompiledLabelBase:
    """A label preset as a compiled base rule: `bucket` / `signature` as `CompiledBase` (from
    the native evaluator), `include` / `review` for explanations, the expansion as shadow."""

    def __init__(self, native, shadow: CompiledBase | None, view_id: str | None):
        self.native, self.shadow, self.view_id = native, shadow, view_id
        self.include = shadow.include if shadow is not None else _NO_EXPLAIN
        self.review = (shadow.review if shadow is not None and shadow.review is not None
                       else _NO_EXPLAIN)

    def _mismatch(self, what: str, data: dict, got, want) -> None:
        key = self.view_id or "-"
        if _shadow_may_log(key):
            log.warning("label_rule_mismatch view=%s item=%s %s native=%s expanded=%s",
                        key, data.get("id"), what, got, want,
                        extra={"data": {"event": "label_rule_mismatch", "view": key,
                                        "item": data.get("id"), "what": what,
                                        "native": got, "expanded": want}})

    def _compare(self, what: str, data: dict, got):
        if self.shadow is None:
            return got
        try:
            want = getattr(self.shadow, what)(data)
        except Exception:  # noqa: BLE001 - the shadow never breaks a view
            log.debug("label shadow %s failed", what, exc_info=True)
            return got
        if want != got:
            self._mismatch(what, data, got, want)
        return got

    def bucket(self, data: dict) -> Literal["include", "review"] | None:
        return self._compare("bucket", data, self.native.bucket(data))

    def signature(self, data: dict) -> str:
        return self._compare("signature", data, self.native.signature(data))


def _label_field_key(rule, ctx: ConditionContext) -> str | None:
    """The label field's key when the rule ticks it: the key stored with the rule (stamped on
    save, so a renamed or duplicated field never changes its meaning), else (a rule saved
    before keys were stored) the Increment field found by name (`named_fields.increment_field`)."""
    if "field" not in rule.where:
        return None
    if rule.field_key is not None:
        return rule.field_key
    from backend.named_fields import increment_field
    return increment_field(ctx.catalog).key


def _compile_label_base(base: dict, ctx: ConditionContext, view_id: str | None
                        ) -> CompiledLabelBase | CompileError:
    from backend.conditions import presets
    try:
        rule = presets.LabelRule.from_json(base)
        field_key = _label_field_key(rule, ctx)
        if "field" in rule.where and field_key is None:
            # never drop the tick silently: the view says its rule isn't applied (plan, risks)
            raise presets.LabelRuleError("label_field_missing", "Label field not found")
        native = presets.compile_label(rule, ctx, field_key)
    except presets.LabelRuleError as e:
        return CompileError((e.message,))
    shadow = None
    try:
        expanded = compile_base(presets.expand_label(rule, ctx, field_key), ctx)
        if not isinstance(expanded, CompileError):
            shadow = expanded
    except presets.LabelRuleError:
        pass  # no expansion (too wide / no label field): native only, no explanations
    return CompiledLabelBase(native, shadow, view_id)


# ---------------------------------------------------------------- sync search hint

def search_hint(cond: dict, ctx: ConditionContext) -> dict:
    """ACC search filters that select a superset of `cond`: only `status in` / `assignedTo in`
    leaves directly under a top-level `all` (or a lone leaf root) narrow it; `{}` = list
    everything (also for a condition that can't be used)."""
    if validate(cond, ctx):
        return {}
    _kind, root = parse(cond)
    if isinstance(root, Leaf):
        top = (root,)
    elif root.op == "all":
        top = tuple(c for c in root.children if isinstance(c, Leaf))
    else:
        return {}
    hint: dict[str, list] = {}
    for lf in top:
        if lf.op != "in":
            continue
        if lf.field == "status":
            values = list(dict.fromkeys(lf.values))
        elif lf.field == "assignedTo":
            if NYA_REF in lf.values and ctx.nya is not None:
                continue  # companies, roles and members: ACC's filter can't say that
            refs = (CONNECTION_REF, NYA_REF)
            values = list(dict.fromkeys(
                ctx.connection_user_id if v in refs else v["person"]
                for v in lf.values if v not in refs or ctx.connection_user_id))
            if not values:
                continue
        else:
            continue
        if lf.field in hint:  # two leaves on one field: both hold, keep the common values
            values = [v for v in hint[lf.field] if v in values]
        hint[lf.field] = values
    return hint
