"""Convert `userInput/flags.json` rules into highlight rules with piece 3 conditions (pure).

Attribute names resolve through the project's field catalog exactly as `flags.py` resolves them
(ACC's "NN - " prefix ignored, case and spacing folded); each listed label becomes every option
id whose display name folds equal to it. A legacy status expands through `flags`'s aliases.

Anything that can't be resolved is reported in `missing` by name ("<attribute>" or
"<attribute>: <label>", never ids) and then no rules are returned: the user decides what to do
with each (import an ACC export that names it, or drop it from the rule). A rule without any
attribute is reported too ("<rule label>: ..."): `flags.py` treats it as inactive (it highlights
nothing), but converted it would be a status-only rule highlighting every open RFI. Deleted with
the legacy flags path (plan Task 12).
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.catalog import Catalog
from backend.conditions.model import CONDITION_VERSION
from backend.flags import _STATUS_ALIASES, _find_attr
from backend.store import fold_name

NO_ATTRIBUTES = "lists no attributes (it highlights nothing today)"


@dataclass(frozen=True)
class ConvertResult:
    rules: list[dict]    # [{id, name, color, enabled, condition}]; empty when anything is missing
    missing: list[str]   # names only, each once, in file order


def _status_values(statuses) -> list[str]:
    out: list[str] = []
    for s in statuses or []:
        s = str(s or "").strip()
        out.extend(_STATUS_ALIASES.get(s.lower(), (s,)))
    return list(dict.fromkeys(out))


def convert_legacy(rules: list[dict], catalog: Catalog) -> ConvertResult:
    """`flags.load_rules` output -> rules for `Store.replace_highlight_rules`, or the names
    the catalog can't resolve."""
    names = catalog.attribute_names()
    out: list[dict] = []
    missing: list[str] = []
    for rule in rules:
        if not rule.get("attributes"):  # legacy: no conditions -> inactive
            missing.append(f"{rule.get('label') or rule['key']}: {NO_ATTRIBUTES}")
            continue
        leaves: list[dict] = []
        statuses = _status_values(rule.get("status"))
        if statuses:
            leaves.append({"field": "status", "op": "in", "values": statuses})
        for attr_name, labels in (rule.get("attributes") or {}).items():
            aid = _find_attr(attr_name, names)
            if aid is None:
                missing.append(str(attr_name))
                continue
            wanted = [str(x) for x in (labels or []) if str(x or "").strip()]
            options = catalog.field(aid).options
            for lab in wanted:
                if not any(o.name and fold_name(o.name) == fold_name(lab) for o in options):
                    missing.append(f"{attr_name}: {lab}")
            folded = {fold_name(lab) for lab in wanted}
            leaves.append({"field": aid, "op": "in",
                           "values": [o.id for o in options
                                      if o.name and fold_name(o.name) in folded]})
        out.append({"id": str(rule["key"]), "name": str(rule.get("label") or rule["key"]),
                    "color": str(rule.get("color") or "orange"), "enabled": True,
                    "condition": {"v": CONDITION_VERSION, "kind": "rfi",
                                  "root": {"all": leaves}}})
    missing = list(dict.fromkeys(missing))
    return ConvertResult(rules=[] if missing else out, missing=missing)
