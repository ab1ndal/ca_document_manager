"""The document kinds the app reads (the only list of them): RFIs (always on) and submittals
(per project, `projects.item_kinds`). Pure; the RFI rules are taken from `rfi_rules`, the
submittal ones from `submittal_rules`, never copied."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from backend import rfi_rules, submittal_rules

logger = logging.getLogger(__name__)

RFI = "rfi"
SUBMITTAL = "submittal"
ALL_KINDS = (RFI, SUBMITTAL)


@dataclass(frozen=True)
class KindRules:
    open_states: frozenset[str]
    terminal_states: frozenset[str]
    ignored_states: frozenset[str]
    status_groups: tuple[tuple[str, tuple[str, ...]], ...]


@dataclass(frozen=True)
class KindSpec:
    kind: str
    noun: str
    noun_plural: str
    number_key: str
    rules: KindRules


SPECS: dict[str, KindSpec] = {
    RFI: KindSpec(RFI, "RFI", "RFIs", "customIdentifier", KindRules(
        open_states=frozenset(rfi_rules.OPEN_STATUSES),
        terminal_states=frozenset(rfi_rules.TERMINAL_STATUSES),
        ignored_states=frozenset(rfi_rules.IGNORED_STATUSES),
        status_groups=rfi_rules.STATUS_GROUPS)),
    SUBMITTAL: KindSpec(SUBMITTAL, "Submittal", "Submittals", "number", KindRules(
        open_states=submittal_rules.OPEN_STATES,
        terminal_states=submittal_rules.TERMINAL_STATES,
        ignored_states=submittal_rules.IGNORED_STATES,
        status_groups=submittal_rules.STATE_GROUPS)),
}


def spec(kind: str) -> KindSpec:
    """The kind's spec; an unknown kind -> ValueError."""
    try:
        return SPECS[kind]
    except (KeyError, TypeError):
        raise ValueError(f"unknown item kind: {kind!r}") from None


def enabled_kinds(project: dict) -> tuple[str, ...]:
    """The kinds a project reads, in `ALL_KINDS` order; RFIs always. Unknown values in the
    stored list are skipped with a warning (never an error: the project keeps working)."""
    stored = project.get("item_kinds")
    if stored is None:
        return (RFI,)
    if not isinstance(stored, (list, tuple)):
        logger.warning("project %s: item_kinds is not a list (%r); RFIs only",
                       project.get("id"), stored)
        return (RFI,)
    unknown = [k for k in stored if k not in SPECS]
    if unknown:
        logger.warning("project %s: unknown item kinds %s ignored", project.get("id"), unknown)
    return tuple(k for k in ALL_KINDS if k == RFI or k in stored)
