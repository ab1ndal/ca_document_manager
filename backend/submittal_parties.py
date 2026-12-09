"""NYA's submittal parties from the store only (submittals plan, Task 6; Definitions "NYA
parties" and "NYA-parties picker options").

Store-only: imports neither `sync_submittals` nor any source. Every path that runs without a
source (setup-save re-derive, preview, the views' `isNya` / NYA due date, the row-memo context
key, decision `evaluate`) reads NYA's parties through `stored_nya_parties`, never through a
source's in-memory `account()` cache (empty after a restart and on another app instance).

- The account's own parties: `item_kind_state(submittal).account_parties` (`[{kind, id}]`),
  written by every sync that calls `account()`.
- Extra parties a PM adds in setup: config `nya_parties:submittal`, a list of `[kind, id]`
  pairs (or `{kind, id}` objects).
"""
from __future__ import annotations

import hashlib
import json
from typing import Callable, Iterable

from backend.submittal_rules import NyaParties

KIND = "submittal"
CONFIG_KEY = "nya_parties:submittal"
PARTY_KINDS = ("company", "role", "user")
_UNNAMED = {"company": "Unnamed company", "role": "Unnamed role", "user": "Unnamed person"}
SEEN_WITH_MAX = 3
EXAMPLES_MAX = 2

NameOf = Callable[[str, str], "str | None"]


def _pairs(value) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for p in value or ():
        if isinstance(p, dict):
            kind, pid = p.get("kind"), p.get("id")
        elif isinstance(p, (list, tuple)) and len(p) == 2:
            kind, pid = p
        else:
            continue
        if isinstance(kind, str) and kind in PARTY_KINDS and isinstance(pid, str) and pid:
            out.add((kind, pid))
    return out


def normalize_setup(value) -> NyaParties:
    """A setup value (`[{kind, id}]` or `[[kind, id]]`) as a party set (bad entries skipped)."""
    return frozenset(_pairs(value))


def setup_parties(store, project_id: str) -> NyaParties:
    """The parties a PM added in setup (config `nya_parties:submittal`)."""
    return frozenset(_pairs(store.get_settings_doc(project_id, CONFIG_KEY).get("value")))


def account_parties(store, project_id: str) -> NyaParties:
    """The connected account's own parties as the last sync stored them (empty before one)."""
    return parties_from_state(store.get_kind_state(project_id, KIND))


def parties_from_state(state: dict | None) -> NyaParties:
    """`account_parties` of a kind state the caller already read (`get_kind_state`)."""
    return frozenset(_pairs((state or {}).get("account_parties")))


def stored_nya_parties(store, project_id: str, *, setup: Iterable | None = None) -> NyaParties:
    """Stored account parties ∪ the setup parties (`setup` given: those instead of the stored
    config, e.g. a setup save or preview applying a new value)."""
    extra = setup_parties(store, project_id) if setup is None else frozenset(_pairs(setup))
    return account_parties(store, project_id) | extra


def stored_company_role_known(store, project_id: str) -> bool | None:
    """Whether the last sync's `account()` could report NYA's company / role (None: no sync
    has stored it yet)."""
    return store.get_kind_state(project_id, KIND).get("company_role_known")


def party_hash(nya: Iterable[tuple[str, str]]) -> str:
    """A stable hash of a party set (`item_kind_state.involvement_hash`)."""
    raw = json.dumps(sorted([list(p) for p in nya]), separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def seen_by_keys(parties: Iterable[dict], account: NyaParties, setup: NyaParties,
                 counts: Callable[[dict], bool]) -> list[str]:
    """`nya_seen_by` keys of the parties that mark the item (`counts(party)`): each matched
    `(kind, id)` tagged `account:` and / or `setup:` by the set that holds it."""
    keys: set[str] = set()
    for p in parties:
        key = (p.get("kind"), p.get("id"))
        if not counts(p):
            continue
        if key in account:
            keys.add(f"account:{key[0]}:{key[1]}")
        if key in setup:
            keys.add(f"setup:{key[0]}:{key[1]}")
    return sorted(keys)


# ---------------------------------------------------------------- picker options

def stored_name_of(store, project_id: str, rows=None) -> NameOf:
    """`name_of(kind, id)` from stored data only: a name a payload carried next to the id,
    else users from `get_people` (ACC user id -> name), companies from the `company_names`
    lookup list, roles from `role_names`. Task 8's `SubmittalNames` replaces it."""
    lookups = store.get_submittal_lookups(project_id)
    companies = {k: (v or {}).get("name") for k, v in (lookups.get("company_names") or {}).items()
                 if isinstance(v, dict)}
    roles = {k: (v.get("name") if isinstance(v, dict) else v)
             for k, v in (lookups.get("role_names") or {}).items()}
    people = store.get_people(project_id)
    payload: dict[tuple[str, str], str] = {}
    for _, derived in rows if rows is not None else store.submittal_rederive_rows(project_id):
        for p in (derived or {}).get("parties") or []:
            if p.get("name") and p.get("kind") and p.get("id"):
                payload.setdefault((p["kind"], p["id"]), p["name"])

    def name_of(kind: str, pid: str) -> str | None:
        if (kind, pid) in payload:
            return payload[(kind, pid)]
        if kind == "user":
            return people.get(pid)
        if kind == "company":
            return companies.get(pid)
        if kind == "role":
            return roles.get(pid)
        return None
    return name_of


def _slots(parties: list[dict]) -> dict[tuple, list[dict]]:
    """The parties of one item grouped by slot: list parties by role, reviewer parties by
    (revision, step)."""
    out: dict[tuple, list[dict]] = {}
    for p in parties:
        if p.get("role") == "reviewer":
            slot = ("reviewer", p.get("revision"), p.get("step"))
        else:
            slot = (p.get("role"),)
        out.setdefault(slot, []).append(p)
    return out


def party_options(store, project_id: str, names: NameOf | None = None, rows=None
                  ) -> tuple[list[dict], str]:
    """The NYA-parties picker options from stored `submittal_derived.parties` (list parties
    and stored revisions' task parties): the distinct company / role / user parties, each
    `{key: (kind, id), name, seenWith, examples}`, sorted by (kind, name, id), and the options
    `version` (first 12 hex digits of sha256 over the keys in option order, so a reorder
    moves it). Unnamed parties are
    "Unnamed company / role / person N" (numbered by id within the kind). `seenWith`: up to 3
    named users seen in the same party slot; `examples`: up to 2 item numbers, sorted."""
    if rows is None:  # `rows`: the caller's `submittal_rederive_rows` read (read once)
        rows = store.submittal_rederive_rows(project_id)
    name_of = names if names is not None else stored_name_of(store, project_id, rows)
    seen: dict[tuple[str, str], dict] = {}
    for item, derived in rows:
        for slot in _slots(list((derived or {}).get("parties") or [])).values():
            users = [p for p in slot if p.get("kind") == "user"]
            for p in slot:
                kind, pid = p.get("kind"), p.get("id")
                if kind not in PARTY_KINDS or not isinstance(pid, str) or not pid:
                    continue
                entry = seen.setdefault((kind, pid), {"with": set(), "examples": set()})
                if item.number:
                    entry["examples"].add(item.number)
                for u in users:
                    if u.get("id") != pid:
                        uname = name_of("user", u["id"])
                        if uname:
                            entry["with"].add(uname)
    unnamed: dict[tuple[str, str], str] = {}
    for kind in PARTY_KINDS:
        nameless = sorted(pid for (k, pid) in seen if k == kind and not name_of(kind, pid))
        for n, pid in enumerate(nameless, start=1):
            unnamed[(kind, pid)] = f"{_UNNAMED[kind]} {n}"
    options = []
    for key, entry in seen.items():
        name = name_of(*key) or unnamed[key]
        options.append({"key": key, "name": name,
                        "seenWith": sorted(entry["with"])[:SEEN_WITH_MAX],
                        "examples": sorted(entry["examples"])[:EXAMPLES_MAX]})
    options.sort(key=lambda o: (o["key"][0], o["name"].casefold(), o["key"][1]))
    # the keys in option order: a ref is an index into this list, so a learned name that
    # reorders the same parties moves the version (an old ref never names another party)
    version = hashlib.sha256(json.dumps([list(o["key"]) for o in options],
                                        separators=(",", ":")).encode("utf-8")
                             ).hexdigest()[:12]
    return options, version
