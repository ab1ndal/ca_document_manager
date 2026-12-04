"""Custom fields the code reads by meaning, found per project by their shown name (pure).

ACC keys custom fields by a per-project id, so code never names one by id: it looks the field
up in the project's field catalog by name (case, spacing and ACC's "NN - " ordering prefix
folded, `fields.norm_attr_name`; hidden fields count, hidden is display-only). No field or
several with the name -> no key and a `problem`; callers leave the value out and say so
(loud, never a silent blank). UCSF's names resolve to the ids the code used before.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from backend.fields import increment_options, norm_attr_name

INCREMENT = "Increment"
TRADE_PARTNER = "Trade Partner"
CCD_NUMBERS = "CCD #, NMA/ACD #"

Problem = Literal["missing", "ambiguous"]


@dataclass(frozen=True)
class NamedField:
    name: str                    # the name looked for
    key: str | None              # the field's key; None when missing or ambiguous
    problem: Problem | None = None

    def describe(self) -> str | None:
        """Plain words for the problem (no ids), None when the field was found."""
        if self.problem == "missing":
            return f'no field named "{self.name}" in this project'
        if self.problem == "ambiguous":
            return f'several fields are named "{self.name}" in this project'
        return None


def find_field(catalog, name: str) -> NamedField:
    """The project's custom field named `name` (folded match on its catalog name)."""
    want = norm_attr_name(name)
    keys = [f.key for f in (catalog.fields if catalog is not None else ())
            if f.origin == "custom" and f.name and norm_attr_name(f.name) == want]
    if len(keys) == 1:
        return NamedField(name, keys[0])
    return NamedField(name, None, "ambiguous" if keys else "missing")


@dataclass(frozen=True)
class IncrementField:
    """The Increment dropdown of a project: its key and option id -> label."""
    key: str | None
    options: dict[str, str] = field(default_factory=dict)
    problem: Problem | None = None

    def warning(self) -> str | None:
        found = NamedField(INCREMENT, self.key, self.problem).describe()
        return (f"The Increment field isn't used to place RFIs: {found}" if found else None)


def increment_field(catalog) -> IncrementField:
    """The Increment field found by name. Its options: the field list's own for that key (user
    decision: a catalog option name can never move an RFI between INC buckets; UCSF), else the
    catalog's named options (a project the field list does not know)."""
    found = find_field(catalog, INCREMENT)
    if found.key is None:
        return IncrementField(None, {}, found.problem)
    options = increment_options(found.key)
    if not options and catalog is not None:
        options = dict(catalog.option_labels().get(found.key) or {})
    return IncrementField(found.key, options)
