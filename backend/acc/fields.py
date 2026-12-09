"""ACC connector field knowledge: the built-in RFI fields, status options, reserved keys,
value-kind inference and per-RFI discovery of custom attributes.

Built-ins are connector code, not project data (per project they can only be hidden).
"""
from __future__ import annotations

import logging
import re

from backend.fields import _UUID, attr_values, epoch_ms_date
from backend.store import DiscoveredField

logger = logging.getLogger(__name__)

# Keys whose values are a fixed set of platform options.
_OPTION_KEYS = frozenset({"status", "rfiTypeId", "priority"})

_TYPE_KINDS = {
    "string": "text",
    "datetime": "date",
    "date": "date",
    "userId": "people",
    "userList": "people",
    "int": "number",
    "locationList": "location",
    "array[object]": "complex",
    "list": "complex",
}


def builtin_value_kind(key: str, type_: str) -> str:
    """What conditions can do with a built-in field, from its key and type."""
    if key in _OPTION_KEYS:
        return "options"
    return _TYPE_KINDS.get(type_, "text")


def _f(key: str, name: str, type_: str, category: str) -> dict:
    return {"key": key, "name": name, "type": type_, "category": category,
            "value_kind": builtin_value_kind(key, type_)}


# The connector's built-in RFI fields, in display order (custom fields come from the catalog).
BUILTIN_RFI_FIELDS: tuple[dict, ...] = (
    _f("customIdentifier", "RFI#", "string", "core"),
    _f("title", "Title", "string", "core"),
    _f("question", "Question", "string", "core"),
    _f("status", "Status", "string", "core"),
    _f("priority", "Priority", "string", "core"),
    _f("id", "RFI ID", "string", "core"),
    _f("createdAt", "Created At", "datetime", "dates"),
    _f("updatedAt", "Updated At", "datetime", "dates"),
    _f("dueDate", "Due (ACC)", "date", "dates"),
    _f("answeredAt", "Answered At", "datetime", "dates"),
    _f("answeredAtV2", "Answered At (V2)", "datetime", "dates"),
    _f("respondedAt", "Responded At", "datetime", "dates"),
    _f("closedAt", "Closed At", "datetime", "dates"),
    _f("openedAt", "Opened At", "datetime", "dates"),
    _f("receivedByNyaAt", "Received by NYA", "datetime", "dates"),
    _f("respondedByNyaAt", "Responded by NYA", "datetime", "dates"),
    _f("backWithNyaSince", "Back with NYA since", "datetime", "dates"),
    # Received by NYA + the project's RFI review time (`review_time`), computed on read; the
    # pair of `dueDate` ("Due (ACC)", what the portal says)
    _f("nyaReviewDue", "NYA due (calculated)", "date", "dates"),
    _f("createdBy", "Created By", "userId", "people"),
    _f("updatedBy", "Updated By", "userId", "people"),
    _f("closedBy", "Closed By", "userId", "people"),
    _f("respondedBy", "Responded By", "userId", "people"),
    _f("answeredBy", "Answered By", "userId", "people"),
    _f("answeredByV2", "Answered By (V2)", "userId", "people"),
    _f("assignedTo", "Assigned To", "userList", "people"),
    _f("reviewers", "Reviewers", "userList", "people"),
    _f("coReviewers", "Co-Reviewers", "userList", "people"),
    _f("watchers", "Watchers", "userList", "people"),
    _f("architects", "Architects", "userList", "people"),
    _f("managerId", "Manager", "userId", "people"),
    _f("constructionManagerId", "Construction Manager", "userId", "people"),
    _f("rfiTypeId", "RFI Type", "string", "workflow"),
    _f("previousStatus", "Previous Status", "string", "workflow"),
    _f("workflowType", "Workflow Type", "string", "workflow"),
    _f("officialResponseStatus", "Official Response Status", "string", "workflow"),
    _f("discipline", "Discipline", "list", "workflow"),
    _f("category", "Category", "list", "workflow"),
    _f("reference", "Reference", "string", "workflow"),
    _f("costImpact", "Cost Impact", "string", "workflow"),
    _f("scheduleImpact", "Schedule Impact", "string", "workflow"),
    _f("commentsCount", "Comments Count", "int", "workflow"),
    _f("locations", "Locations", "locationList", "location"),
    _f("locationDescription", "Location Details", "string", "location"),
    _f("attachmentsCount", "Attachments Count", "int", "attachments"),
    _f("virtualFolderUrn", "Virtual Folder URN", "string", "attachments"),
    _f("responses", "Responses", "array[object]", "responses"),
    _f("draftResponses", "Draft Responses", "array[object]", "responses"),
    _f("suggestedAnswer", "Suggested Answer", "string", "responses"),
    _f("officialResponse", "Official Response", "string", "responses"),
)

# (id, display name), names as in frontend/src/lib/labels.js STATUS.
STATUS_OPTIONS: tuple[tuple[str, str], ...] = (
    ("draft", "Draft"),
    ("submitted", "Submitted"),
    ("open", "Open"),
    ("openRev1", "Open (Rev. 1)"),
    ("openRev2", "Open (Rev. 2)"),
    ("answered", "Answered"),
    ("answeredManager", "Answered (Manager)"),
    ("answeredRev1", "Answered (Rev. 1)"),
    ("answeredRev2", "Answered (Rev. 2)"),
    ("rejected", "Rejected"),
    ("closed", "Closed"),
    ("void", "Void"),
)

# Built-ins whose value is a list of names the project defines (no option ids): conditions
# filter them as options named by their distinct stored values (`conditions.fields`).
VALUE_LIST_KEYS = ("discipline", "category")

# Engine pseudo-field keys (condition builder); never catalog fields.
RESERVED_FIELD_KEYS = frozenset({"daysOpen", "anyText"})
BUILTIN_KEYS: frozenset[str] = frozenset(f["key"] for f in BUILTIN_RFI_FIELDS)
# Built-ins the views compute for the table only (`views.RESPONDED_FIELD`): never offered to
# conditions (no value there) nor as a received-by fallback date.
VIEW_ONLY_KEYS: frozenset[str] = frozenset({"respondedByNyaAt", "backWithNyaSince",
                                           "nyaReviewDue"})


def custom_key_allowed(key: str) -> bool:
    """A custom attribute key may be stored unless empty, a built-in key, reserved or in the
    NYA internal columns' `nya:` namespace."""
    return (bool(key) and key not in BUILTIN_KEYS and key not in RESERVED_FIELD_KEYS
            and not key.startswith("nya:"))


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ].*)?$")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def infer_value_kind(value) -> str:
    """Kind of one stored custom-attribute value: options (UUID), date (ISO text, or a 13-digit
    epoch-milliseconds number at midnight UTC, how ACC stores some date fields), number or
    text."""
    if isinstance(value, bool):
        return "text"
    if epoch_ms_date(value) is not None:
        return "date"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        if _UUID.match(value):
            return "options"
        if _ISO_DATE.match(value):
            return "date"
        if _NUMBER.match(value):
            return "number"
    return "text"


def discover_rfi(rfi: dict) -> dict[str, DiscoveredField]:
    """The custom fields one RFI carries a value for: inferred kinds, option ids (UUID values)
    and ACC's name for the attribute. Built-in and reserved keys are skipped (logged)."""
    out: dict[str, DiscoveredField] = {}
    for attr in rfi.get("customAttributes") or []:
        if not isinstance(attr, dict):
            continue
        key = attr.get("id")
        values = attr_values(attr)
        if not key or not values:
            continue
        if not custom_key_allowed(key):
            logger.info("custom field %r skipped: built-in or reserved key", key)
            continue
        name = str(attr.get("name") or "").strip() or None
        found = DiscoveredField(
            kinds={infer_value_kind(v) for v in values},
            options={v for v in values if isinstance(v, str) and _UUID.match(v)},
            name=name,
        )
        if key in out:
            out[key].merge(found)
        else:
            out[key] = found
    return out
