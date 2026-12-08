"""RFI comments and the full activity log: crawl signature, storage cleanup and the detail-panel
timeline (pure helpers).

The panel payload never carries ACC ids, option ids or property codes: people, locations, the
RFI type and custom attributes are resolved to names (unknown -> neutral text), fields we have no
label for are left out, and only RFI content (titles, text, statuses, dates) is shown as-is.

Comment shape (APS `GET rfis/{id}/comments`): `{id, body, createdBy, createdAt, updatedAt,
source: "web"|"email"}`. Activity entry shape: see `backend.activity`.
"""
from __future__ import annotations

import json
import logging
import math
import re

from backend.acc import stats
from backend.attachments import shown_names
from backend.acc.fields import STATUS_OPTIONS
from backend.fields import (UNLABELLED_OPTION, _option_text, attr_values, date_value_text,
                            is_uuid)
from backend.rfi_columns import parse_ts
from backend.rfi_rules import OPEN_STATUSES

logger = logging.getLogger(__name__)

MAX_VALUE_CHARS = 200
_MAX_DEPTH = 32
_WORD_VERB = re.compile(r"^[A-Za-z][A-Za-z ]{0,39}$")

UNKNOWN_USER = "Unknown user"
UNKNOWN_LOCATION = "Unknown location"
UNKNOWN_TYPE = "Unknown type"
_NEUTRAL = {"role": "Role", "company": "Company", "group": "Group"}
_STATUS_WORDS = dict(STATUS_OPTIONS)  # ACC status code -> the words the app shows

# ACC activity verbs we word ourselves; other plain-word verbs are humanized
# ("statusChange" -> "Status change"); anything else reads "Updated".
_VERBS = {
    "create": "Created the RFI",
    "created": "Created the RFI",
    "update": "Updated",
    "updated": "Updated",
    "delete": "Deleted the RFI",
    "deleted": "Deleted the RFI",
}

# What an activity entry is about (`model`; entries stored before it was kept: inferred) ->
# wording per verb. The RFI itself uses _VERBS.
_MODEL_WORDS = {
    "response": ("Added a response", "Edited a response", "Deleted a response"),
    "officialresponse": ("Added an official response", "Edited the official response",
                         "Deleted the official response"),
    "comment": ("Commented", "Edited a comment", "Deleted a comment"),
    "attachment": ("Added an attachment", "Updated an attachment", "Removed an attachment"),
}
_VERB_INDEX = {"create": 0, "created": 0, "add": 0, "added": 0, "update": 1, "updated": 1,
               "edit": 1, "edited": 1, "delete": 2, "deleted": 2, "remove": 2, "removed": 2}
# differences listing files (`[{displayName, fileName, ...}]`): shown by their real names
_ATTACHMENT_PROPERTIES = {"responseAttachments": "Attachments", "attachments": "Attachments",
                          "officialResponseAttachments": "Attachments"}

# propertyName -> (label, kind). kind: text | list | enum | status | date | datetime | people |
# location | type. Properties not listed here (sync versions, permissions, ...) are hidden.
_PROPERTIES = {
    "title": ("Title", "text"),
    "question": ("Question", "text"),
    "status": ("Status", "status"),
    "dueDate": ("Due date", "date"),
    "startDate": ("Start date", "date"),
    "assignedTo": ("Assigned to", "people"),
    "managerId": ("Manager", "people"),
    "constructionManagerId": ("Construction manager", "people"),
    "reviewers": ("Reviewers", "people"),
    "coReviewers": ("Co-reviewers", "people"),
    "architects": ("Architects", "people"),
    "watchers": ("Watchers", "people"),
    "distributionList": ("Distribution list", "people"),
    "answeredBy": ("Answered by", "people"),
    "closedBy": ("Closed by", "people"),
    "respondedBy": ("Responded by", "people"),
    "answeredAt": ("Answered", "datetime"),
    "closedAt": ("Closed", "datetime"),
    "respondedAt": ("Responded", "datetime"),
    "priority": ("Priority", "enum"),
    "discipline": ("Discipline", "list"),
    "category": ("Category", "list"),
    "costImpact": ("Cost impact", "enum"),
    "scheduleImpact": ("Schedule impact", "enum"),
    "reference": ("Reference", "text"),
    "locations": ("Locations", "location"),
    "location": ("Locations", "location"),
    "locationDescription": ("Location details", "text"),
    "rfiTypeId": ("Type", "type"),
    "officialResponse": ("Official response", "text"),
    "suggestedAnswer": ("Suggested answer", "text"),
}


def comments_signature(row: dict) -> str | None:
    """Comments are re-read when the RFI's `updatedAt` or `commentsCount` changes."""
    if not isinstance(row, dict) or not row.get("updatedAt"):
        return None
    count = row.get("commentsCount")
    return f"{row['updatedAt']}|{'' if count is None else count}"


def has_no_comments(row: dict) -> bool:
    """ACC says the RFI has no comments (`commentsCount` 0): no call needed."""
    try:
        return row.get("commentsCount") is not None and int(row["commentsCount"]) == 0
    except (TypeError, ValueError):
        return False


# What we keep of an activity entry, and of the RFI snapshot inside it: the entry itself plus
# the condition-builder leaves (status, people/roles, type, custom attributes, locations, due
# date, priority, impacts, discipline/category). Long text (question, responses, official
# response, description, suggested answer...) is dropped: the stored RFI has the current text.
ACTIVITY_ENTRY_KEYS = ("id", "published", "actor", "verb", "model", "differences")
ACTIVITY_SNAPSHOT_KEYS = (
    "id", "status", "previousStatus", "assignedTo", "managerId", "constructionManagerId",
    "reviewers", "coReviewers", "architects", "watchers", "distributionList", "createdBy",
    "answeredBy", "closedBy", "respondedBy", "rfiTypeId", "customAttributes", "locations",
    "dueDate", "priority", "costImpact", "scheduleImpact", "discipline", "category",
)


def log_is_current(entries) -> bool:
    """A stored activity log is current when it is a list whose dict entries all carry `model`
    (logs stored before `model` was kept are re-read, never guessed). Empty list = current;
    None (never read) = not current."""
    if not isinstance(entries, list):
        return False
    return all("model" in e for e in entries if isinstance(e, dict))


def trim_activity(entries) -> list[dict]:
    """Activity entries as stored: ACTIVITY_ENTRY_KEYS plus a snapshot (`rfi`) cut down to
    ACTIVITY_SNAPSHOT_KEYS. Non-dict entries are dropped."""
    out = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        kept = {k: e[k] for k in ACTIVITY_ENTRY_KEYS if k in e}
        snap = e.get("rfi")
        if isinstance(snap, dict):
            kept["rfi"] = {k: snap[k] for k in ACTIVITY_SNAPSHOT_KEYS if k in snap}
        out.append(kept)
    return out


def activity_entry_ok(entry) -> bool:
    """The shape we rely on (`rfis/{id}/activities` is undocumented): a dict with a parseable
    `published` time and, when present, a list of `differences`. Entries failing it are kept
    as stored today but drop out of the timeline and the received date."""
    if not isinstance(entry, dict) or _when(entry.get("published")) is None:
        return False
    diffs = entry.get("differences")
    return diffs is None or isinstance(diffs, list)


def count_unparseable(entries) -> int:
    """Activity entries of one RFI that fail `activity_entry_ok`; a payload that is not a list
    at all (None = never read is fine) counts as one."""
    if entries is None:
        return 0
    if not isinstance(entries, (list, tuple)):
        return 1
    return sum(1 for e in entries if not activity_entry_ok(e))


def trim_activity_checked(entries, *, where: str = "an RFI") -> tuple[list[dict], int]:
    """`trim_activity(entries)` (the same list) plus the number of entries we cannot parse.
    Counted in `stats` totals `activity_unparseable`; a batch where nothing parses (ACC changed
    the shape?) is logged as a warning. `where` names the RFI for the log (no ACC ids)."""
    bad = count_unparseable(entries)
    if bad:
        stats.record_unparseable_activity(bad)
        total = len(entries) if isinstance(entries, (list, tuple)) else 1
        if bad >= total:
            logger.warning("ACC activity log of %s: none of %d entries could be read (unexpected "
                           "shape); its history is missing", where, total)
    return trim_activity(entries), bad


def _clean_text(text: str) -> str:
    # NUL and lone UTF-16 surrogates are rejected by jsonb: one bad value must not block a crawl
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def json_safe(value, depth: int = 0):
    """A JSON value Postgres jsonb accepts: NUL characters removed, lone surrogates -> "?",
    NaN/inf -> None."""
    if depth > _MAX_DEPTH:
        return None
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {_clean_text(str(k)): json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v, depth + 1) for v in value]
    if value is None or isinstance(value, (bool, int)):
        return value
    return _clean_text(str(value))


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _when(value) -> str | None:
    """The ISO timestamp as ACC sent it, when it parses."""
    try:
        return value if isinstance(value, str) and parse_ts(value) is not None else None
    except (TypeError, ValueError):
        return None


def _status_code(value):
    """A status difference value: the code, also when wrapped as {"name": <code>}."""
    return value.get("name") if isinstance(value, dict) else value


def last_open_round_at(entries):
    """#53: the start of the RFI's current open round in a stored activity log: the `published`
    time of the latest entry whose `status` difference moves into an open status from a
    non-open one (a reopen; also the first opening), as `rfi_rules.reopen_stamp`. None when the
    log has none.
    Used once per RFI to fill `rfi_derived.open_round_at` for RFIs the sync never saw reopen."""
    latest = None
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        at = _when(e.get("published"))
        if at is None or not isinstance(e.get("differences"), list):
            continue
        for d in e["differences"]:
            if (isinstance(d, dict) and d.get("propertyName") == "status"
                    and _status_code(d.get("newValue")) in OPEN_STATUSES
                    and _status_code(d.get("oldValue")) not in OPEN_STATUSES):
                t = parse_ts(at)
                latest = t if latest is None or t > latest else latest
    return latest


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_VALUE_CHARS else text[:MAX_VALUE_CHARS - 1].rstrip() + "…"


def _person_name(value, people: dict) -> str:
    if isinstance(value, dict):
        kind = str(value.get("type") or value.get("objectType") or "").lower()
        if kind in _NEUTRAL:
            return _text(value.get("name")) or _NEUTRAL[kind]
        for key in ("id", "oxygenId", "autodeskId"):
            name = people.get(str(value.get(key) or ""))
            if name:
                return name
        return _text(value.get("displayName")) or _text(value.get("name")) or UNKNOWN_USER
    if isinstance(value, (str, int)) and str(value).strip():
        return people.get(str(value).strip()) or UNKNOWN_USER
    return ""


_MENTION_DECODER = json.JSONDecoder()
_MENTION_KEYS = ("type", "id", "oxygenId", "autodeskId", "name")


def replace_mentions(text, people: dict):
    """ACC text with inline mentions (`@{"type": "user", "id": ..., "name": ...}`) -> `@<name>`:
    a user by the people map (id, oxygenId, autodeskId), else the mention's own name, else
    "Unknown user"; a role/company/group by its name, else the neutral word. A mention that is
    not a parseable JSON object is left exactly as written (text is never dropped). Non-text
    values come back unchanged."""
    if not isinstance(text, str) or "@{" not in text:
        return text
    out, pos = [], 0
    while True:
        at = text.find("@{", pos)
        if at < 0:
            break
        try:
            obj, end = _MENTION_DECODER.raw_decode(text, at + 1)
        except ValueError:
            obj, end = None, at + 2
        if isinstance(obj, dict) and any(k in obj for k in _MENTION_KEYS):
            out.append(text[pos:at])
            out.append("@" + _person_name(obj, people or {}))
        else:
            out.append(text[pos:end])
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _items(value) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, str) and "," in value:
        return [v.strip() for v in value.split(",") if v.strip()]
    return value if isinstance(value, list) else [value]


def _format(value, kind: str, ctx: dict) -> str | None:
    if kind == "status":
        return _plain(value) or None
    if kind in ("date", "datetime"):
        if isinstance(value, dict):  # {"name": <ISO text>}
            value = value.get("name")
        return _when(value)
    if kind == "people":
        names = [_person_name(v, ctx.get("people") or {}) for v in _items(value)]
        return ", ".join(n for n in names if n) or None
    if kind == "location":
        locs = ctx.get("locations") or {}
        names = []
        for v in _items(value):
            if isinstance(v, dict):
                name = _text(v.get("name"))
                names.append((name if name and not is_uuid(name) else "")
                             or locs.get(v.get("id")) or UNKNOWN_LOCATION)
            elif str(v).strip():
                names.append(locs.get(str(v).strip()) or UNKNOWN_LOCATION)
        return ", ".join(names) or None
    if kind == "type":
        types = ctx.get("types") or {}
        if isinstance(value, dict):
            known = str(types.get(str(value.get("id") or "")) or "").strip()
            name = _text(value.get("name"))
            return known or (name if name and not is_uuid(name) else UNKNOWN_TYPE)
        if not _text(value):
            return None
        return str(types.get(value) or "").strip() or UNKNOWN_TYPE
    # text / list / enum / status: plain values; an object reads as its name, an id never shows
    parts = [replace_mentions(_plain(v), ctx.get("people") or {})
             for v in (value if isinstance(value, list) else [value])]
    text = _clip(", ".join(p for p in parts if p))
    return text or None


def _plain(value) -> str:
    """One text/list value for display: text as is, an object by its name, an id (or an object
    without a usable name) as the neutral option text."""
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return _plain(name)
        return UNLABELLED_OPTION if value.get("id") else ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    text = str(value).strip()
    return UNLABELLED_OPTION if is_uuid(text) else text


def _custom_change(diff: dict, ctx: dict) -> dict | None:
    aid = str(diff.get("customAttributeId") or "")
    label = (ctx.get("attr_labels") or {}).get(aid)
    if not label:
        return None  # a field the catalog does not know (no label, and ids are never shown)
    options = (ctx.get("option_map") or {}).get(aid, {})
    is_date = aid in (ctx.get("date_keys") or ())

    def fmt(value):
        values = attr_values({"values": value})
        if is_date:  # a date may come wrapped as {"name": <epoch ms or ISO text>}
            values = [date_value_text(v.get("name") if isinstance(v, dict) and "id" not in v
                                      else v) for v in values]
        texts = (_option_text(v, options) for v in values)
        return _clip(", ".join(t for t in texts if t)) or None

    return {"field": str(label), "kind": "date" if is_date else "text",
            "from": fmt(diff.get("oldValue")), "to": fmt(diff.get("newValue"))}


def _file_names(value) -> str | None:
    """Files of an attachment difference by their real names (`displayName`; an id-only or
    missing one -> "Attachment N"), never ACC's internal file name or urn."""
    files = [v for v in _items(value) if isinstance(v, dict)]
    if not files:
        return None
    entries = [{"name": _text(f.get("displayName")) or _text(f.get("name")) or None,
                "file": _text(f.get("fileName"))} for f in files]
    return _clip(", ".join(shown_names(entries)))


def _change(diff, ctx: dict) -> dict | None:
    if not isinstance(diff, dict):
        return None
    files_label = _ATTACHMENT_PROPERTIES.get(str(diff.get("propertyName") or ""))
    if files_label:
        old, new = _file_names(diff.get("oldValue")), _file_names(diff.get("newValue"))
        if (old is None and new is None) or old == new:
            return None
        return {"field": files_label, "kind": "text", "from": old, "to": new}
    if diff.get("customAttributeId"):
        change = _custom_change(diff, ctx)
    else:
        spec = _PROPERTIES.get(str(diff.get("propertyName") or ""))
        if spec is None:
            return None
        label, kind = spec
        change = {"field": label,
                  "kind": "text" if kind in ("people", "location", "type", "list") else kind,
                  "from": _format(diff.get("oldValue"), kind, ctx),
                  "to": _format(diff.get("newValue"), kind, ctx)}
    if change is None or (change["from"] is None and change["to"] is None):
        return None
    if change["kind"] == "status":
        _status_words(change)
    if change["from"] == change["to"]:
        return None
    return change


def _status_words(change: dict) -> None:
    """Known ACC status codes -> the app's words ("openRev1" -> "Open (Rev. 1)"), shown as
    text; a code we do not know keeps kind "status" (the UI words it)."""
    values = [v for v in (change["from"], change["to"]) if v is not None]
    if values and all(v in _STATUS_WORDS for v in values):
        change["kind"] = "text"
        for side in ("from", "to"):
            if change[side] is not None:
                change[side] = _STATUS_WORDS[change[side]]


def _action(verb) -> str:
    verb = _text(verb)
    if not verb:
        return "Updated"
    known = _VERBS.get(verb.lower())
    if known:
        return known
    if not _WORD_VERB.match(verb):
        return "Updated"
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", verb).strip().lower()
    return words[0].upper() + words[1:]


def _model(entry: dict) -> str:
    """What the entry is about: "response", "officialresponse", "comment", "attachment" or
    "rfi". Without `model` (entries stored before it was kept) a response is recognised by its
    response differences."""
    model = re.sub(r"[^a-z]", "", _text(entry.get("model")).lower())
    if not model:
        props = {str(d.get("propertyName") or "") for d in entry.get("differences") or []
                 if isinstance(d, dict)}
        return "response" if any(p.startswith("response") for p in props) else "rfi"
    if model in ("rfiresponse", "response"):
        return "response"
    if "officialresponse" in model:
        return "officialresponse"
    if "comment" in model:
        return "comment"
    if "attachment" in model:
        return "attachment"
    if "response" in model:
        return "response"
    return "rfi"


def _entry_action(entry: dict) -> str:
    words = _MODEL_WORDS.get(_model(entry))
    if words is not None:
        i = _VERB_INDEX.get(_text(entry.get("verb")).lower())
        if i is not None:
            return words[i]
    return _action(entry.get("verb"))


def _actor(entry: dict, people: dict) -> str | None:
    actor = entry.get("actor")
    if not isinstance(actor, dict):
        return None
    for key in ("id", "oxygenId", "autodeskId"):
        name = people.get(str(actor.get(key) or ""))
        if name:
            return name
    return _text(actor.get("displayName")) or _text(actor.get("name")) or None


def activity_timeline(entries, ctx: dict) -> list[dict] | None:
    """Stored activity entries -> `[{at, who, action, changes: [{field, kind, from, to}]}]`,
    newest first. `who` None = unknown person. `kind` tells the UI how to show a value:
    "status" (an ACC status code we have no words for) or "enum" (priority / impact), both
    worded by the UI; "date"
    (a calendar day), "datetime", "text".
    None when the log was never read."""
    if entries is None:
        return None
    people = ctx.get("people") or {}
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        at = _when(e.get("published"))
        if at is None:
            continue
        changes = [c for c in (_change(d, ctx) for d in e.get("differences") or []) if c]
        action = _entry_action(e)
        if action == "Updated" and not changes:
            continue  # only hidden fields changed (sync versions, permissions...): noise
        out.append({"at": at, "who": _actor(e, people), "action": action, "changes": changes})
    out.sort(key=lambda x: parse_ts(x["at"]), reverse=True)
    return out


def comment_list(comments, people: dict) -> list[dict] | None:
    """Stored comments -> `[{at, who, text, edited, viaEmail}]`, newest first; empty bodies
    skipped. None when the comments were never read."""
    if comments is None:
        return None
    out = []
    for c in comments:
        if not isinstance(c, dict):
            continue
        text = c.get("body") if isinstance(c.get("body"), str) else ""
        at = _when(c.get("createdAt"))
        if not text.strip() or at is None:
            continue
        updated = _when(c.get("updatedAt"))
        name = people.get(str(c.get("createdBy") or "").strip()) or None
        out.append({"at": at, "who": name, "text": replace_mentions(text.strip(), people),
                    "edited": bool(updated and parse_ts(updated) > parse_ts(at)),
                    "viaEmail": str(c.get("source") or "").lower() == "email"})
    out.sort(key=lambda x: parse_ts(x["at"]), reverse=True)
    return out
