"""Row highlights for a view: a project's highlight rules (piece 4) or the legacy flags.

`projects.highlight_source` picks the source per project, read per request:
- `rules`: the project's enabled `highlight_rules` (kind `rfi`), compiled once per request
  through piece 3's condition engine, in priority order (position 0 first). A rule that can't
  be compiled is inactive (no row gets it; the view still loads); a rule that raises while
  matching a row counts as no match. Each is logged once per rule per request.
- `legacy`: today's `userInput/flags.json` + `backend.flags`, unchanged. When the project already
  has enabled rules, each row is also checked against them (the *shadow*) and the comparison
  counted in `SHADOW`; the shadow never changes, delays on error, or breaks the legacy answer.

Wire shape (unchanged): `row["flags"]` = rule keys in priority order; `flagDefs` =
`[{key, label, color, active}]`.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from backend import flags as flag_rules
from backend.conditions.engine import compile as compile_condition
from backend.conditions.model import CompileError, kind_of, referenced_fields
from backend.highlight_palette import color_or_gray

logger = logging.getLogger(__name__)

KIND = "rfi"
SOURCES = ("legacy", "rules")
DEFAULT_SOURCE = "legacy"  # a project without a row (or an unknown value) keeps today's flags
RULE_UNREADABLE = "This rule could not be read"
WARN_RULES_UNREADABLE = ("Highlight rules could not be checked — rows are not highlighted; "
                         "reload, or ask an admin if this stays")
FIELD_GONE = "A field this rule uses no longer exists"
SHADOW_LOG_MAX = 2000  # (project, RFI) mismatches logged per process; then one "not logged" line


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


class ShadowCounter:
    """Per-process counts of legacy-vs-rules comparisons per project (reset on restart). A
    mismatch is logged once per (project, RFI) per process (at most `SHADOW_LOG_MAX` of them;
    then one line saying the rest are only counted), never once per row per request."""

    def __init__(self):
        self._mu = threading.Lock()
        self._counts: dict[str, dict[str, int]] = {}
        self._logged: set[tuple[str, str]] = set()
        self._log_full = False

    def record(self, project_id: str, rfi_number, legacy_keys: list[str],
               rule_keys: list[str], rfi_id=None) -> bool:
        """Count one check; a mismatch when the lists differ in content or order. Returns
        whether they matched. An RFI without a number is told apart by `rfi_id` for the
        once-only log (the message never shows the id)."""
        same = list(legacy_keys) == list(rule_keys)
        number = str(rfi_number or "").strip() or "(no number)"
        log_it = say_full = False
        with self._mu:
            c = self._counts.setdefault(project_id, {"checked": 0, "mismatches": 0})
            c["checked"] += 1
            c["mismatches"] += 0 if same else 1
            key = (project_id, number if str(rfi_number or "").strip()
                   else f"id:{rfi_id}")
            if not same and key not in self._logged:
                if len(self._logged) < SHADOW_LOG_MAX:
                    self._logged.add(key)
                    log_it = True
                elif not self._log_full:
                    self._log_full = say_full = True
        if log_it:
            logger.warning("highlight shadow mismatch %s RFI %s: %s -> %s", project_id, number,
                           list(legacy_keys), list(rule_keys))
        elif say_full:
            logger.warning("highlight shadow: further mismatching RFIs are counted but not "
                           "logged (see the admin health counts)")
        return same

    def counts(self) -> dict[str, dict[str, int]]:
        with self._mu:
            return {pid: dict(c) for pid, c in self._counts.items()}

    def clear(self) -> None:
        with self._mu:
            self._counts.clear()
            self._logged.clear()
            self._log_full = False


SHADOW = ShadowCounter()


@dataclass
class HighlightEval:
    """One request's highlights: `defs` (the view's `flagDefs`), `row(data) -> keys`, and
    `legacy_inactive` (legacy source only: a legacy flag is inactive -> the admin warning)."""
    defs: list[dict]
    row: Callable[[dict], list[str]]
    legacy_inactive: bool = False
    rules: list[CompiledRule] = field(default_factory=list)
    unreadable: bool = False  # rules source: the rules could not be compiled at all
    # False: `row` has side effects (the legacy source counting its shadow): rows built with
    # it must not be cached
    pure: bool = True


def _conditions(rules: list[dict]) -> list:
    return [r.get("condition") for r in rules]


def for_view(store, project_id: str, catalog, cond_ctx_factory: Callable[[list], Any],
             source: str, *, shadow: bool = True) -> HighlightEval:
    """The request's highlights from `source` (`rules` | `legacy`). `cond_ctx_factory(conds)`
    returns the condition context to compile the enabled rules' conditions `conds` with; it is
    called only when there is at least one enabled rule (rules source) — on the legacy source
    only for the shadow. `shadow=False`: the legacy source never checks (or counts) the rules
    (snapshots, and the second build of a conditions-shadow request)."""
    if source == "rules":
        enabled = _enabled_in_order(store.list_highlight_rules(project_id, KIND))
        compiled, unreadable = _compile_for_view(project_id, enabled, cond_ctx_factory)
        logged: set = set()
        return HighlightEval(defs=[r.definition() for r in compiled],
                             row=lambda data: row_highlights(data, compiled, logged),
                             rules=compiled, unreadable=unreadable)

    legacy = flag_rules.resolve(flag_rules.load_rules(), catalog.attribute_names(),
                                catalog.option_labels())
    defs = [f.definition() for f in legacy]
    inactive = any(not f.active for f in legacy)
    shadow = _shadow_rules(store, project_id, cond_ctx_factory) if shadow else []
    if not shadow:
        return HighlightEval(defs=defs, row=lambda data: flag_rules.row_flags(data, legacy),
                             legacy_inactive=inactive)

    logged = set()

    def row(data: dict) -> list[str]:
        keys = flag_rules.row_flags(data, legacy)
        try:
            SHADOW.record(project_id, data.get("customIdentifier"), keys,
                          row_highlights(data, shadow, logged), rfi_id=data.get("id"))
        except Exception:  # noqa: BLE001 - the shadow never affects the legacy answer
            if "shadow" not in logged:
                logged.add("shadow")
                logger.warning("highlight shadow for %s failed", project_id, exc_info=True)
        return keys

    return HighlightEval(defs=defs, row=row, legacy_inactive=inactive, pure=False)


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


def _shadow_rules(store, project_id: str,
                  cond_ctx_factory: Callable[[list], Any]) -> list[CompiledRule]:
    """The project's enabled rules compiled for the shadow; [] when there are none (no context
    is built) or anything fails (logged; the legacy answer stands on its own)."""
    try:
        enabled = _enabled_in_order(store.list_highlight_rules(project_id, KIND))
    except KeyError:  # no project row (the pre-projects project before registration)
        return []
    except Exception:  # noqa: BLE001
        logger.warning("highlight shadow for %s: rules not read", project_id, exc_info=True)
        return []
    if not enabled:
        return []
    try:
        return compile_rules(enabled, cond_ctx_factory(_conditions(enabled)))
    except Exception:  # noqa: BLE001
        logger.warning("highlight shadow for %s: rules not compiled", project_id, exc_info=True)
        return []
