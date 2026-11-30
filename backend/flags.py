"""Row flags (e.g. orange "impacting work in field"), defined in `userInput/flags.json`.

A rule works like an ACC saved filter: the RFI status is in `status` and, for every listed
custom attribute, the RFI has at least one of the listed option labels. Attribute names match
with or without ACC's "NN - " ordering prefix; names and option labels come from
`fieldList.json` plus labels learned from an ACC RFI export. A rule whose attribute (or all of
an attribute's labels) cannot be resolved yet is inactive: it flags nothing and the view
carries one warning.

Status "open" also covers "openRev1"/"openRev2" (ACC's revise-and-resubmit states, which the
app treats as open everywhere else); "answered" also covers "answeredManager"/"answeredRev1"/
"answeredRev2" (all shown by ACC as "Open - Answered").
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from backend.fields import attr_values, norm_attr_name, norm_label

logger = logging.getLogger(__name__)

FLAGS_PATH = Path(__file__).parent / "userInput" / "flags.json"
WARN_FLAGS_INACTIVE = "Orange flags need option labels — import an ACC RFI export"
_STATUS_ALIASES = {"open": ("open", "openRev1", "openRev2"),
                   "answered": ("answered", "answeredManager", "answeredRev1", "answeredRev2")}


@dataclass(frozen=True)
class Condition:
    name: str
    attr_id: str | None
    option_ids: frozenset
    labels: frozenset  # normalised labels (free-text values match these too)


@dataclass(frozen=True)
class Flag:
    key: str
    label: str
    color: str
    statuses: frozenset
    conditions: tuple
    active: bool
    missing: tuple  # what could not be resolved ("attribute" or "attribute: label")

    def definition(self) -> dict:
        return {"key": self.key, "label": self.label, "color": self.color,
                "active": self.active}


@lru_cache(maxsize=1)
def _default_rules() -> tuple:
    return tuple(load_rules(FLAGS_PATH))


def load_rules(path: str | Path | None = None) -> list[dict]:
    """Valid rules from a flags file; bad entries are logged and skipped, a missing or broken
    file means no flags."""
    if path is None:
        return [dict(r) for r in _default_rules()]
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("flags file %s not loaded: %s", path, e)
        return []
    rules = []
    for item in raw if isinstance(raw, list) else []:
        if (isinstance(item, dict) and str(item.get("key") or "").strip()
                and isinstance(item.get("attributes"), dict)):
            rules.append(item)
        else:
            logger.warning("flags: skipped invalid rule %r", item)
    return rules


def _statuses(values) -> frozenset:
    out: set[str] = set()
    for v in values or []:
        v = str(v or "").strip()
        out.update(_STATUS_ALIASES.get(v.lower(), (v,)))
    return frozenset(out)


def _find_attr(name: str, names: dict[str, str]) -> str | None:
    wanted = norm_attr_name(name)
    hits = [aid for aid, n in names.items() if norm_attr_name(n) == wanted]
    if len(hits) > 1:
        exact = [aid for aid in hits if norm_label(names[aid]) == norm_label(name)]
        hits = exact
    return hits[0] if len(hits) == 1 else None


def resolve(rules, names: dict[str, str], options: dict[str, dict[str, str]]) -> list[Flag]:
    """Resolve rules against attribute names (id -> name) and option labels."""
    out: list[Flag] = []
    for rule in rules:
        conditions, missing, active = [], [], True
        for attr_name, labels in (rule.get("attributes") or {}).items():
            labels = [str(x) for x in (labels or []) if str(x or "").strip()]
            aid = _find_attr(attr_name, names)
            if aid is None:
                missing.append(str(attr_name))
                active = False
                conditions.append(Condition(attr_name, None, frozenset(), frozenset()))
                continue
            by_label: dict[str, set[str]] = {}
            for oid, lab in (options.get(aid) or {}).items():
                by_label.setdefault(norm_label(lab), set()).add(oid)
            ids: set[str] = set()
            for lab in labels:
                found = by_label.get(norm_label(lab))
                if found:
                    ids |= found
                else:
                    missing.append(f"{attr_name}: {lab}")
            if not ids:
                active = False
            conditions.append(Condition(attr_name, aid, frozenset(ids),
                                        frozenset(norm_label(x) for x in labels)))
        if not conditions:
            active = False
        out.append(Flag(key=str(rule["key"]), label=str(rule.get("label") or rule["key"]),
                        color=str(rule.get("color") or "orange"),
                        statuses=_statuses(rule.get("status")), conditions=tuple(conditions),
                        active=active, missing=tuple(missing)))
    return out


def _values_by_attr(data: dict) -> dict[str, list]:
    out: dict[str, list] = {}
    for attr in data.get("customAttributes") or []:
        if isinstance(attr, dict) and attr.get("id"):
            out.setdefault(str(attr["id"]), []).extend(attr_values(attr))
    return out


def row_flags(data: dict, flags: list[Flag]) -> list[str]:
    """Keys of the active flags that `data` (a raw stored RFI) matches."""
    hits: list[str] = []
    values = None
    for flag in flags:
        if not flag.active or (flag.statuses and data.get("status") not in flag.statuses):
            continue
        if values is None:
            values = _values_by_attr(data)
        ok = True
        for cond in flag.conditions:
            vals = values.get(cond.attr_id or "", [])
            if not any((isinstance(v, str) and v in cond.option_ids)
                       or norm_label(v) in cond.labels for v in vals):
                ok = False
                break
        if ok:
            hits.append(flag.key)
    return hits
