"""What counts as NYA (plan `docs/superpowers/plans/2026-12-09-shared-nya-parties.md`, D1/D2).

One project setting (`app_config` key `DOC_KEY`, a versioned settings document) shared by RFIs
and submittals:

    {"v": 1,
     "picks": [{"kind": "company", "id": "273700666", "members": true}],
     "people": {"added": ["<user id>"], "removed": [{"id": "<user id>", "at": "2026-12-20"}]},
     "names": {"company:273700666": "NYA"}}

`resolve` (pure) turns it into a `NyaSet`: the connected account (always), the picked
companies / roles (typed parties), and users (picked, added by hand, or a stored person whose
`people.company` folds to a picked company's name), each with an optional `until` day (taken
out: entries after that day do not count them). While the document is absent `load` answers
None and every caller keeps today's behaviour exactly (the connection alone, the old
`nya_parties:submittal` key for submittals).

Members are derived on read; `KNOWN_KEY` (config, not a view input) remembers the members the
rule pass has seen (first-seen day, and the day a member's company moved away), so a new member
is audited once (`nya_member_found`) and a member who left keeps counting for history before
that day.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from backend.fields import norm_label

PT = ZoneInfo("America/Los_Angeles")
logger = logging.getLogger(__name__)


def today_pt() -> date:
    """Today's Pacific date: the day a taken-out person's removal is judged against."""
    return datetime.now(PT).date()


DOC_KEY = "nya_parties"
KNOWN_KEY = "nya_parties_known"
DOC_VERSION = 1
PICK_KINDS = ("company", "role", "user")
GROUP_KINDS = ("company", "role")
MAX_PICKS = 50
MAX_PEOPLE = 200
MAX_ID = 200
MAX_NAME = 200
NYA_PEOPLE_TEXT = "NYA (company, roles and people)"

# The day an activity entry was published (Pacific), set by `conditions.history.received_at`
# around each entry's evaluation; unset = today (`ConditionContext.now_pt`).
ENTRY_DAY: contextvars.ContextVar[date | None] = contextvars.ContextVar("nya_entry_day",
                                                                        default=None)


class BadDoc(ValueError):
    """A `nya_parties` document that can't be used (plain-language message)."""


# ---------------------------------------------------------------- the resolved set

@dataclass(frozen=True)
class NyaSet:
    """Who counts as NYA. `users`: user id -> last day they count (None = no end); the
    connection is never in `users` (its matching keeps today's untyped rules). `groups`:
    typed `(kind, id)` company / role parties. `picks`: the doc's own picks (no members),
    what removing a pick may undo for submittals. `how`: user id -> how they were found
    (`company:<id>`, `added`, `pick`)."""
    connection: str | None
    users: Mapping[str, date | None] = field(default_factory=dict)
    groups: frozenset = frozenset()
    picks: frozenset = frozenset()
    how: Mapping[str, str] = field(default_factory=dict)
    answers: bool = False  # D5 (`answersByPeople`, off by default): NYA people's responses count

    def active_users(self, day: date | None) -> frozenset:
        """Users (not the connection) who count on `day` (None: every user)."""
        return frozenset(u for u, until in self.users.items()
                         if until is None or day is None or day <= until)

    def parties(self, today: date | None = None) -> frozenset:
        """Typed `(kind, id)` parties counting on `today` (submittals): groups + active users
        (+ the connection as a user)."""
        out = set(self.groups) | {("user", u) for u in self.active_users(today)}
        if self.connection:
            out.add(("user", self.connection))
        return frozenset(out)

    def hash(self, today: date | None = None) -> str:
        """The setting (connection, typed picks, D5) plus the members actually matched, with
        their removal days and who counts on `today` (Pacific, default now): a removal day
        passing changes it; storing a person nobody picked does not."""
        day = today if today is not None else today_pt()
        raw = json.dumps({"c": self.connection, "g": sorted(map(list, self.groups)),
                          "u": sorted([u, d.isoformat() if d else None]
                                      for u, d in self.users.items()),
                          "now": sorted(self.active_users(day)),
                          **({"a": 1} if self.answers else {})},
                         sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def matches(self, value, day: date | None, *, nested: bool) -> bool:
        """Typed match of a stored people value (dicts `{id, type}`, lists, plain ids). Users:
        a dict typed `user` or untyped by `id` / `oxygenId` / `autodeskId`; plain text by
        id (`nested`: substring, as the activity log's `_mentions`; else equality). Companies /
        roles: only a dict of that `type` with that `id` (never text, never untyped).
        `nested`: follow nested dicts too (history semantics)."""
        users = self.active_users(day)
        if not users and not self.groups:
            return False
        return _typed(value, users, self.groups, nested, 0)


_MAX_DEPTH = 8
_ID_KEYS = ("id", "oxygenId", "autodeskId")


def _typed(value, users: frozenset, groups: frozenset, nested: bool, depth: int) -> bool:
    if depth > _MAX_DEPTH or value is None:
        return False
    if isinstance(value, str):
        if not value:
            return False
        if nested:
            return any(u in value for u in users)
        return value in users
    if isinstance(value, dict):
        kind = str(value.get("type") or value.get("objectType") or "").strip().lower()
        if kind in ("", "user"):
            if any(str(value.get(k)) in users for k in _ID_KEYS if value.get(k)):
                return True
        elif kind in GROUP_KINDS:
            if any((kind, str(value.get(k))) in groups for k in ("id", "oxygenId")
                   if value.get(k)):
                return True
        if nested:
            return any(_typed(v, users, groups, nested, depth + 1) for v in value.values()
                       if isinstance(v, (dict, list)))
        return False
    if isinstance(value, list):
        return any(_typed(v, users, groups, nested, depth + 1) for v in value)
    return False


# ---------------------------------------------------------------- the document

def _day(value) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _id(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID:
        raise BadDoc("Some picks or people are not valid")
    return value.strip()


def check_doc(doc) -> dict:
    """The document normalised (sorted, deduplicated), or BadDoc. Max `MAX_PICKS` picks and
    `MAX_PEOPLE` people (added + removed), ids non-empty strings, removal days ISO dates."""
    if not isinstance(doc, dict) or doc.get("v", DOC_VERSION) != DOC_VERSION:
        raise BadDoc("This setting could not be read")
    picks_raw = doc.get("picks") or []
    people = doc.get("people") or {}
    names = doc.get("names") or {}
    if not isinstance(picks_raw, list) or not isinstance(people, dict) \
            or not isinstance(names, dict):
        raise BadDoc("This setting could not be read")
    if len(picks_raw) > MAX_PICKS:
        raise BadDoc(f"At most {MAX_PICKS} companies, roles and people can be picked")
    picks: dict[tuple[str, str], dict] = {}
    for p in picks_raw:
        if not isinstance(p, dict) or p.get("kind") not in PICK_KINDS:
            raise BadDoc("Some picks are not valid")
        key = (p["kind"], _id(p.get("id")))
        entry = {"kind": key[0], "id": key[1]}
        if key[0] == "company":
            members = p.get("members", True)
            if not isinstance(members, bool):
                raise BadDoc("Some picks are not valid")
            entry["members"] = members
        picks[key] = entry
    added_raw = people.get("added") or []
    removed_raw = people.get("removed") or []
    if not isinstance(added_raw, list) or not isinstance(removed_raw, list):
        raise BadDoc("This setting could not be read")
    added = sorted({_id(a) for a in added_raw})
    removed: dict[str, str] = {}
    for r in removed_raw:
        if not isinstance(r, dict):
            raise BadDoc("Some people are not valid")
        day = _day(r.get("at"))
        if day is None:
            raise BadDoc("Some people are not valid")
        uid = _id(r.get("id"))
        removed[uid] = min(removed.get(uid, day.isoformat()), day.isoformat())
    if len(added) + len(removed) > MAX_PEOPLE:
        raise BadDoc(f"At most {MAX_PEOPLE} people can be added or taken out")
    clean_names = {}
    for k, v in names.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip():
            clean_names[k] = v.strip()[:MAX_NAME]
    out = {"v": DOC_VERSION,
           "picks": [picks[k] for k in sorted(picks)],
           "people": {"added": added,
                      "removed": [{"id": u, "at": removed[u]} for u in sorted(removed)]},
           "names": dict(sorted(clean_names.items()))}
    answers = doc.get("answersByPeople", False)
    if not isinstance(answers, bool):
        raise BadDoc("This setting could not be read")
    if answers:
        out["answersByPeople"] = True
    for k in ("confirmedHash",):
        if isinstance(doc.get(k), str):
            out[k] = doc[k]
    pending = _pending(doc.get("pendingRemovals"))
    if pending:
        out["pendingRemovals"] = [{"kind": k, "id": i} for k, i in sorted(pending)]
    return out


def _pending(raw) -> frozenset[tuple[str, str]]:
    if not isinstance(raw, list):
        return frozenset()
    return frozenset((p["kind"], p["id"]) for p in raw
                     if isinstance(p, dict) and p.get("kind") in PICK_KINDS
                     and isinstance(p.get("id"), str) and p["id"])


def pending_removals(doc) -> frozenset[tuple[str, str]]:
    """The picks a confirm removed whose submittal marks are still to be undone (stored with
    the document as `pendingRemovals`; cleared after a successful submittal pass)."""
    return _pending((doc or {}).get("pendingRemovals")) if isinstance(doc, dict) else frozenset()


def resolve(doc, companies: Mapping[str, str], connection_id: str | None, *,
            names: Mapping[str, str] | None = None,
            known: Mapping[str, dict] | None = None) -> NyaSet:
    """The `NyaSet` of a document (`check_doc` first; BadDoc when it can't be used).
    `companies`: stored user id -> company name (`store.get_companies`); `names`:
    `"company:<id>"` -> a name a lookup knows (the doc's own `names` count too);
    `known`: the rule pass's members (`KNOWN_KEY` `members`: user id -> {"found", "left"}),
    whose `left` day ends a member whose company moved away. A taken-out person counts until
    their removal day; the connection always counts and is never in `users`."""
    doc = check_doc(doc)
    names = dict(names or {})
    groups = frozenset((p["kind"], p["id"]) for p in doc["picks"] if p["kind"] in GROUP_KINDS)
    picks = frozenset((p["kind"], p["id"]) for p in doc["picks"])
    removed = {r["id"]: _day(r["at"]) for r in doc["people"]["removed"]}
    users: dict[str, date | None] = {}
    how: dict[str, str] = {}

    def add(uid: str, why: str, until: date | None = None) -> None:
        if not uid or uid == connection_id:
            return
        if uid in users:
            have = users[uid]
            users[uid] = None if have is None or until is None else max(have, until)
            return
        users[uid] = until
        how[uid] = why

    for p in doc["picks"]:
        if p["kind"] == "user":
            add(p["id"], "pick")
    for uid in doc["people"]["added"]:
        add(uid, "added")
    for p in doc["picks"]:
        if p["kind"] != "company" or not p.get("members", True):
            continue
        key = f"company:{p['id']}"
        folded = {norm_label(n) for n in (doc["names"].get(key), names.get(key)) if n}
        folded.discard("")
        if not folded:
            continue
        for uid, company in companies.items():
            if norm_label(company) in folded:
                add(uid, key)
        for uid, info in (known or {}).items():
            left = _day((info or {}).get("left")) if isinstance(info, dict) else None
            if left is not None and (info.get("how") or key) == key and uid not in users:
                add(uid, key, left)
    for uid, day in removed.items():
        if uid in users:
            have = users[uid]
            users[uid] = day if have is None else min(have, day)
    return NyaSet(connection=connection_id or None, users=users, groups=groups, picks=picks,
                  how=how, answers=bool(doc.get("answersByPeople")))


def connection_only(connection_id: str | None) -> NyaSet:
    return NyaSet(connection=connection_id or None)


# ---------------------------------------------------------------- store glue

def lookup_names(store, project_id: str) -> dict[str, str]:
    """`"company:<id>"` / `"role:<id>"` -> name from the stored submittal lookups (payload,
    admin, export, history, learned)."""
    lookups = store.get_submittal_lookups(project_id)
    out: dict[str, str] = {}
    for kind in GROUP_KINDS:
        for pid, v in (lookups.get(f"{kind}_names") or {}).items():
            name = v.get("name") if isinstance(v, dict) else v
            if isinstance(name, str) and name.strip():
                out[f"{kind}:{pid}"] = name.strip()
    return out


def stored_doc(store, project_id: str) -> dict:
    """`{"version", "value"}` of the shared document (value None = never saved)."""
    return store.get_settings_doc(project_id, DOC_KEY)



def clear_pending(store, project_id: str, done) -> None:
    """After a submittal pass undid the marks of `done` picks: take them off the stored
    `pendingRemovals` (a compare-and-set, no audit row: bookkeeping of an audited save; a save
    meanwhile keeps its own list). Never fails the pass."""
    try:
        stored = stored_doc(store, project_id)
        value = stored.get("value")
        pending = pending_removals(value)
        left = pending - frozenset(done)
        if not pending or left == pending:
            return
        new = {k: v for k, v in value.items() if k != "pendingRemovals"}
        if left:
            new["pendingRemovals"] = [{"kind": k, "id": i} for k, i in sorted(left)]
        store.put_settings_docs(project_id, [(DOC_KEY, new, stored["version"])], "sync",
                                audit=None)
    except Exception:  # noqa: BLE001 - kept: the next pass undoes them again (idempotent)
        logger.warning("project %s: pending NYA pick removals not cleared", project_id,
                       exc_info=True)

def known_members(store, project_id: str) -> dict | None:
    """The rule pass's `KNOWN_KEY` value (`{"members": {uid: {"found", "how", "left"?}}}`), or
    None before the first pass."""
    value = store.get_config(project_id, KNOWN_KEY)
    return value if isinstance(value, dict) else None


def load(store, project_id: str, *, doc=None, connection_id: str | None = None,
         identity_read: bool = True) -> NyaSet | None:
    """The project's `NyaSet`, or None while the document is absent (today's behaviour).
    `doc`: a proposed value (preview) instead of the stored one. An unusable stored document
    -> None with a warning (never crashes a view or a sync)."""
    if doc is None:
        doc = stored_doc(store, project_id).get("value")
        if doc is None:
            return None
    if connection_id is None and identity_read:
        connection_id = (store.get_acc_identity(project_id) or {}).get("user_id") or None
    try:
        checked = check_doc(doc)
    except BadDoc as e:
        import logging
        logging.getLogger(__name__).warning("project %s: NYA parties not used: %s",
                                            project_id, e)
        return None
    needs_members = any(p["kind"] == "company" and p.get("members", True)
                        for p in checked["picks"])
    companies = store.get_companies(project_id) if needs_members else {}
    names = lookup_names(store, project_id) if needs_members else {}
    known = (known_members(store, project_id) or {}).get("members") if needs_members else None
    return resolve(checked, companies, connection_id, names=names, known=known)


def member_ids(nya: NyaSet) -> set[str]:
    """Users found through a company pick (not picked or added by hand)."""
    return {u for u, why in nya.how.items() if why.startswith("company:")}


def note_members(store, project_id: str, *, today: date, by: str = "system") -> list[str]:
    """The rule pass's member bookkeeping (**the caller holds a sync lock**): members found
    through a company pick and not known yet are remembered (audited `nya_member_found` once
    each, except on the first pass, which only seeds the list); a known member no longer
    found (their company moved away) gets a `left` day, so history before it still counts.
    Returns the newly found user ids. No document: nothing (None stored)."""
    doc = stored_doc(store, project_id).get("value")
    if doc is None:
        return []
    try:
        checked = check_doc(doc)
    except BadDoc:
        return []
    connection = (store.get_acc_identity(project_id) or {}).get("user_id") or None
    raw = known_members(store, project_id)
    known = dict((raw or {}).get("members") or {})
    nya = resolve(checked, store.get_companies(project_id), connection,
                  names=lookup_names(store, project_id), known=None)
    now_members = {u: nya.how[u] for u in member_ids(nya)}
    found: list[str] = []
    changed = raw is None
    for uid, how in sorted(now_members.items()):
        info = known.get(uid)
        if info is None:
            known[uid] = {"found": today.isoformat(), "how": how}
            changed = True
            if raw is not None:
                found.append(uid)
        elif info.get("left"):
            known[uid] = {k: v for k, v in info.items() if k != "left"}
            changed = True
    for uid, info in known.items():
        if uid not in now_members and isinstance(info, dict) and not info.get("left"):
            known[uid] = {**info, "left": today.isoformat()}
            changed = True
    if changed:
        store.set_config(project_id, KNOWN_KEY, {"members": dict(sorted(known.items()))})
    for uid in found:
        store.add_audit(project_id, by, "nya_member_found",
                        {"personId": uid, "how": now_members[uid]})
    return found


def seed_known(store, project_id: str, nya: NyaSet, *, today: date) -> None:
    """Remember `nya`'s current members without auditing them (a confirm: the PM just saw the
    list). Members already known keep their entries."""
    raw = known_members(store, project_id)
    known = dict((raw or {}).get("members") or {})
    for uid in sorted(member_ids(nya)):
        known.setdefault(uid, {"found": today.isoformat(), "how": nya.how[uid]})
    store.set_config(project_id, KNOWN_KEY, {"members": dict(sorted(known.items()))})


def uses_nya_ref(cond) -> bool:
    """True when a condition (any JSON) holds a `{"ref": "nya"}` value."""
    stack: list = [cond]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item == {"ref": "nya"}:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def parties_of(nya: NyaSet | None, today: date | None) -> frozenset:
    return nya.parties(today) if nya is not None else frozenset()



def answerers(nya: NyaSet | None, connection_id: str | None, today: date | None = None):
    """Whose responses count as NYA's answer (#53 "answered as reviewer", "Responded by NYA"):
    the connected account (a str, today's rule) unless "What counts as NYA" is saved with
    `answersByPeople` on (D5, off by default): then the connection + every NYA person who
    counts on `today` (Pacific, default now; a taken-out person stops after their removal
    day) (a frozenset; `rfi_rules.answer_ids` accepts both)."""
    if nya is None or not nya.answers:
        return connection_id
    out = set(nya.active_users(today if today is not None else today_pt()))
    conn = connection_id or nya.connection
    if conn:
        out.add(conn)
    return frozenset(out)


def answers_set(store, project_id: str) -> NyaSet | None:
    """The set D5 answers with, read once **before** a store transaction (never inside one:
    a CLI pool has two connections): None unless the saved document turns
    `answersByPeople` on. Read errors propagate (never a quiet fallback)."""
    doc = stored_doc(store, project_id).get("value")
    if not isinstance(doc, dict) or doc.get("answersByPeople") is not True:
        return None
    return load(store, project_id, doc=doc)


def store_answerers(store, project_id: str, connection_id: str | None):
    """`answerers` for a store's group pass: the connection alone (one config read) unless the
    saved document turns `answersByPeople` on."""
    return answerers(answers_set(store, project_id), connection_id)
