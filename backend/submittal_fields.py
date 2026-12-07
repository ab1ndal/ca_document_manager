"""The built-in field catalog of kind `submittal` (submittals plan, Task 6): one field per
neutral record key (`sources.submittals.record_json`, except `RECORD_ONLY_KEYS`), plus the
derived values the views compute (Task 9). Shaped like `acc.fields.BUILTIN_RFI_FIELDS`
(`{key, name, type, category, value_kind}`) so `catalog.build_catalog` can take it (Task 8).

Value kinds are written out per key (never derived from `acc.fields._TYPE_KINDS`, which has no
`partylist` and whose option keys are RFI keys). Party fields are `text` over the resolved
names (never `people`: those operators take person-directory ids, which cannot name a company
or role, and ids never reach the UI)."""
from __future__ import annotations

# `extra` record keys (adapter-mapped source fields): neutral key -> (type, display name). The
# keys are neutral; only the source key each comes from lives in the adapter.
from backend.acc.submittals import MAPPED_EXTRA_KEYS

# Field types a submittal field may have (`partylist`: a list of `{name, isNya, response?,
# open?}`, never `array[object]`, which the frontend treats as RFI responses).
FIELD_TYPES = frozenset({"string", "int", "date", "datetime", "partylist"})

_VALUE_KIND_BY_TYPE = {"string": "text", "int": "number", "date": "date",
                       "datetime": "date", "partylist": "text"}


def _f(key: str, name: str, type_: str, category: str, value_kind: str | None = None) -> dict:
    if type_ not in FIELD_TYPES:
        raise ValueError(f"unknown submittal field type {type_!r}")
    return {"key": key, "name": name, "type": type_, "category": category,
            "value_kind": value_kind or _VALUE_KIND_BY_TYPE[type_]}


# From the stored record, in display order.
RECORD_FIELDS: tuple[dict, ...] = (
    _f("number", "Submittal No.", "string", "core"),
    _f("title", "Title", "string", "core"),
    _f("description", "Description", "string", "core"),
    _f("specSection", "Spec section", "string", "core", "options"),
    _f("specTitle", "Spec title", "string", "core"),
    _f("package", "Package", "string", "core", "options"),
    _f("type", "Type", "string", "core", "options"),
    _f("state", "Status", "string", "core", "options"),
    _f("statusLabel", "Source status", "string", "core"),
    _f("priority", "Priority", "string", "core"),
    _f("revision", "Revision", "int", "core"),
    _f("ballInCourt", "Ball in court", "partylist", "people"),
    _f("reviewers", "Reviewers", "partylist", "people"),
    _f("manager", "Manager", "string", "people"),
    _f("subcontractor", "Subcontractor", "string", "people"),
    _f("watchers", "Watchers", "partylist", "people"),
    _f("response", "Response", "string", "review", "options"),
    _f("responseComment", "Response comment", "string", "review"),
    _f("dueDate", "Due date", "date", "dates"),
    _f("requiredOnSiteDate", "Required on site", "date", "dates"),
    _f("requiredApprovalDate", "Required approval date", "date", "dates"),
    _f("submitterDueDate", "Submitter due date", "date", "dates"),
    _f("managerDueDate", "Manager due date", "date", "dates"),
    _f("leadTimeDays", "Lead time (days)", "int", "dates"),
    _f("receivedFromSubmitter", "Received from submitter", "datetime", "dates"),
    _f("sentToReviewAt", "Sent to review", "datetime", "dates"),
    _f("returnedAt", "Returned from review", "datetime", "dates"),
    _f("respondedAt", "Responded at", "datetime", "dates"),
    _f("createdAt", "Created at", "datetime", "dates"),
    _f("publishedAt", "Published at", "datetime", "dates"),
    _f("updatedAt", "Updated at", "datetime", "dates"),
)

# The adapter's extra keys (Task 5), each with its own type and name.
EXTRA_FIELDS: tuple[dict, ...] = tuple(
    _f(key, name, type_, "more") for key, (_, type_, name) in MAPPED_EXTRA_KEYS.items())

# Computed by the views from the derived row (Task 9).
DERIVED_FIELDS: tuple[dict, ...] = (
    _f("receivedByNyaAt", "Received by NYA", "datetime", "nya"),
    _f("respondedByNyaAt", "Responded by NYA", "datetime", "nya"),
    _f("daysHeld", "Days held", "int", "nya"),
    _f("nyaDueDate", "NYA due (ACC)", "date", "nya"),
    # Received by NYA + the project's NYA review time in business days (Mon-Fri, no
    # holidays; `submittal_revisions.REVIEW_DAYS_KEY`), computed on read
    _f("nyaReviewDue", "NYA review due (business days)", "date", "nya"),
    _f("attachmentsCount", "Files", "int", "nya"),
)

BUILTIN_FIELDS: tuple[dict, ...] = RECORD_FIELDS + EXTRA_FIELDS + DERIVED_FIELDS
BUILTIN_KEYS: frozenset[str] = frozenset(f["key"] for f in BUILTIN_FIELDS)
DERIVED_KEYS: frozenset[str] = frozenset(f["key"] for f in DERIVED_FIELDS)
PARTY_KEYS: frozenset[str] = frozenset({"ballInCourt", "reviewers", "watchers", "manager",
                                        "subcontractor"})

if len(BUILTIN_KEYS) != len(BUILTIN_FIELDS):  # pragma: no cover - a coding error
    raise RuntimeError("duplicate submittal field key")


def field(key: str) -> dict | None:
    """The built-in field of `key`, or None."""
    return next((f for f in BUILTIN_FIELDS if f["key"] == key), None)


# The columns a new submittal view shows, in order (the rest are listed, hidden).
DEFAULT_SHOWN: tuple[str, ...] = ("number", "title", "specSection", "state", "ballInCourt",
                                  "receivedByNyaAt", "respondedByNyaAt", "nyaReviewDue",
                                  "daysHeld", "nyaDueDate")


def default_columns() -> list[dict]:
    """A new submittal view's `{key, label, type, order, enabled}` columns: `DEFAULT_SHOWN`
    first (shown), then every other built-in field in catalog order (hidden: listed, never
    dropped)."""
    shown = [field(k) for k in DEFAULT_SHOWN]
    rest = [f for f in BUILTIN_FIELDS if f["key"] not in DEFAULT_SHOWN]
    return [{"key": f["key"], "label": f["name"], "type": f["type"], "order": i + 1,
             "enabled": f["key"] in DEFAULT_SHOWN}
            for i, f in enumerate(shown + rest)]
