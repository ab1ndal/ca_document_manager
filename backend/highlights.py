"""Row highlights for a view: the project's highlight rules (piece 4).

The project's enabled `highlight_rules` of the view's kind (`rfi` by default) are compiled once
per request through piece 3's condition engine, in priority order (position 0 first). A rule
that can't be compiled is inactive (no row gets it; the view still loads); a rule that raises
while matching a row counts as no match. Each is logged once per rule per request.

The legacy `flags.json` source is retired: a project row still on `highlight_source = legacy`
(possible until the schema contract) is served its rules, logged at ERROR once per process and
project (fix: `highlights_cli set-source --project <id> rules`).

Wire shape (unchanged): `row["flags"]` = rule keys in priority order; `flagDefs` =
`[{key, label, color, active}]`.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from backend.conditions.engine import compile as compile_condition
from backend.conditions.model import CompileError, kind_of, referenced_fields
from backend.highlight_palette import color_or_gray

logger = logging.getLogger(__name__)

KIND = "rfi"
RULE_UNREADABLE = "This rule could not be read"
WARN_RULES_UNREADABLE = ("Highlight rules could not be checked — rows are not highlighted; "
                         "reload, or ask an admin if this stays")
FIELD_GONE = "A field this rule uses no longer exists"


@dataclass(frozen=True)
class CompiledRule:
    key: str
    label: str
    color: str
    active: bool
    error: str | None
    compiled: Any  # engine `Compiled` (None when inactive)

    def definition(self) -> dict:
        return {"key": self.key, "label": self.label, "color": self.color,
                "active": self.active}


def _enabled_in_order(rules: list[dict]) -> list[dict]:
    rules = [r for r in rules if r.get("enabled", True)]
    return sorted(rules, key=lambda r: r.get("position", 0))  # stable: store order on ties


def compile_rule(cond, cond_ctx):
    """Piece 3's `compile`, stricter for highlights: a field the catalog no longer knows (which
    the engine evaluates as false, so the rule would silently match nothing) is a
    `CompileError` too. May raise like `compile`."""
    got = compile_condition(cond, cond_ctx)
    if isinstance(got, CompileError):
        return got
    if any(kind_of(key, cond_ctx.catalog) is None for key in referenced_fields(cond)):
        return CompileError((FIELD_GONE,))
    return got


def compile_rules(rules: list[dict], cond_ctx) -> list[CompiledRule]:
    """The enabled `rules` in priority order, each compiled once. Never raises: a rule whose
    condition can't be used (or whose compile fails unexpectedly) is inactive with a plain
    `error`, logged once."""
    out: list[CompiledRule] = []
    for rule in _enabled_in_order(rules):
        key = str(rule.get("id"))
        label = str(rule.get("name") or key)
        color = color_or_gray(rule.get("color"))
        try:
            got = compile_rule(rule.get("condition"), cond_ctx)
        except Exception as e:  # noqa: BLE001 - a broken rule never breaks the view
            logger.warning("highlight rule %s not checked: %s", key, e, exc_info=True)
            out.append(CompiledRule(key, label, color, False, RULE_UNREADABLE, None))
            continue
        if isinstance(got, CompileError):
            error = "; ".join(got.messages) or RULE_UNREADABLE
            logger.warning("highlight rule %s not checked: %s", key, error)
            out.append(CompiledRule(key, label, color, False, error, None))
            continue
        out.append(CompiledRule(key, label, color, True, None, got))
    return out


def row_highlights(data: dict, compiled: list[CompiledRule],
                   logged: set | None = None) -> list[str]:
    """Keys of the active rules `data` (a raw stored RFI) matches, in priority order. A rule
    that raises counts as no match; logged once per rule per `logged` set (one per request)."""
    hits: list[str] = []
    for rule in compiled:
        if not rule.active:
            continue
        try:
            ok = rule.compiled.matches(data)
        except Exception as e:  # noqa: BLE001 - one bad value never breaks the view
            if logged is None or rule.key not in logged:
                if logged is not None:
                    logged.add(rule.key)
                logger.warning("highlight rule %s failed on a row: %s", rule.key, e)
            continue
        if ok:
            hits.append(rule.key)
    return hits


_RETIRED_SOURCE_LOGGED: set[str] = set()
_RETIRED_SOURCE_LOCK = threading.Lock()


def note_retired_source(project: dict | None) -> None:
    """Log at ERROR (once per process and project) a project row still on a retired highlight
    source (`legacy`): it is served its rules all the same."""
    source = (project or {}).get("highlight_source")
    if not project or source in (None, "rules"):
        return
    pid = str(project.get("id") or "")
    with _RETIRED_SOURCE_LOCK:
        first = pid not in _RETIRED_SOURCE_LOGGED
        _RETIRED_SOURCE_LOGGED.add(pid)
    if first:
        logger.error("project %s is on retired highlight source %r: served its highlight "
                     "rules; run highlights_cli set-source --project %s rules", pid, source, pid)


@dataclass
class HighlightEval:
    """One request's highlights: `defs` (the view's `flagDefs`) and `row(data) -> keys`."""
    defs: list[dict]
    row: Callable[[dict], list[str]]
    rules: list[CompiledRule] = field(default_factory=list)
    unreadable: bool = False  # the rules could not be compiled at all
    # the field keys the active rules read, once per request (the view adds the
    # `HIGHLIGHT_KEYS` values to the data only when one is read)
    reads: frozenset = frozenset()


def _conditions(rules: list[dict]) -> list:
    return [r.get("condition") for r in rules]


def for_view(store, project_id: str, cond_ctx_factory: Callable[[list], Any], *,
             project: dict | None = None, kind: str = KIND) -> HighlightEval:
    """The request's highlights from the project's enabled rules of `kind` (a view of one
    document kind never shows another kind's rules). `cond_ctx_factory(conds)` returns the
    condition context (of that kind) to compile the enabled rules' conditions `conds` with; it
    is called only when there is at least one enabled rule. `project`: the row the request
    read (a retired `legacy` source is logged, see `note_retired_source`)."""
    note_retired_source(project)
    enabled = _enabled_in_order(store.list_highlight_rules(project_id, kind))
    compiled, unreadable = _compile_for_view(project_id, enabled, cond_ctx_factory)
    logged: set = set()
    return HighlightEval(defs=[r.definition() for r in compiled],
                         row=lambda data: row_highlights(data, compiled, logged),
                         rules=compiled, unreadable=unreadable,
                         reads=frozenset().union(*(r.compiled.reads for r in compiled
                                                   if r.active)))


def _compile_for_view(project_id: str, enabled: list[dict],
                      cond_ctx_factory: Callable[[list], Any]) -> tuple[list[CompiledRule], bool]:
    """The enabled rules compiled for a rules-source view, and whether the condition context
    could not be built (then every rule is inactive with `RULE_UNREADABLE`; the view renders
    and warns)."""
    if not enabled:
        return [], False
    try:
        ctx = cond_ctx_factory(_conditions(enabled))
    except Exception:  # noqa: BLE001 - the view renders without highlights, and says so
        logger.warning("highlight rules for %s not checked: no condition context", project_id,
                       exc_info=True)
        return [CompiledRule(str(r.get("id")), str(r.get("name") or r.get("id")),
                             color_or_gray(r.get("color")), False, RULE_UNREADABLE, None)
                for r in enabled], True
    return compile_rules(enabled, ctx), False
