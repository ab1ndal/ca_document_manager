"""NYA review time per document kind (pure; setup flow plan Task 2, comment #12).

The contract's review time: how long NYA has after "Received by NYA" to respond. One setting
per kind in app_config `review_time:<kind>` = `{"days": 1..90, "unit": "business"}` (business =
Mon-Fri, no holidays, `business_days`). A save is business days only (user answer
2026-12-08); `calendar` exists only as the RFI default below.

Defaults while nothing is saved under the new key (existing projects keep today's output):
- RFI: 7 calendar days (the INC 3 log's "Due (+7 days)", formerly `inc3_log.DUE_OFFSET`);
- submittal: the old key `review_business_days:submittal` (an int, business days) when
  valid, else 21 business days. A submittal save also writes the old key (servers of the
  previous release read it during a deploy; drop the double write in a later release).

Each key is its own kind's view context input (`store.kind_config_key`: `review_time:rfi` is
RFI context, the `:submittal` keys submittal context), so a change rebuilds only that kind's
groups."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from backend.business_days import add_business_days

DAYS_MIN, DAYS_MAX = 1, 90
CALENDAR, BUSINESS = "calendar", "business"
KEY_PREFIX = "review_time:"
LEGACY_SUBMITTAL_KEY = "review_business_days:submittal"


@dataclass(frozen=True)
class ReviewTime:
    days: int
    unit: str            # CALENDAR | BUSINESS
    saved: bool = False  # saved by someone (`review_time:<kind>` or the old submittal key)


DEFAULTS = {"rfi": ReviewTime(7, CALENDAR), "submittal": ReviewTime(21, BUSINESS)}


def config_key(kind: str) -> str:
    return KEY_PREFIX + kind


def valid_days(value) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and DAYS_MIN <= value <= DAYS_MAX)


def review_time(kind: str, saved, legacy=None) -> ReviewTime:
    """The kind's review time from the stored `review_time:<kind>` value (`saved`) and, for
    submittals, the old `review_business_days:submittal` value (`legacy`). An invalid stored
    value counts as unset. A valid old submittal value counts as saved (someone set it)."""
    if (isinstance(saved, dict) and saved.get("unit") == BUSINESS
            and valid_days(saved.get("days"))):
        return ReviewTime(saved["days"], BUSINESS, True)
    if kind == "submittal" and valid_days(legacy):
        return ReviewTime(legacy, BUSINESS, True)
    return DEFAULTS.get(kind, DEFAULTS["rfi"])


def read(store, project_id: str, kind: str) -> ReviewTime:
    """`review_time` from the store's config (one read, two for submittals)."""
    legacy = (store.get_config(project_id, LEGACY_SUBMITTAL_KEY)
              if kind == "submittal" else None)
    return review_time(kind, store.get_config(project_id, config_key(kind)), legacy)


def stored_value(days: int) -> dict:
    """What a save writes under `config_key(kind)`."""
    return {"days": int(days), "unit": BUSINESS}


def parse_body(body) -> int | None:
    """A PUT body -> its days, else None (422): `{"days": n, "unit"?: "business"}` or
    today's frontend's `{"reviewBusinessDays": n}`; n 1..90."""
    if not isinstance(body, dict):
        return None
    if "days" in body:
        if body.get("unit", BUSINESS) != BUSINESS:
            return None
        days = body["days"]
    else:
        days = body.get("reviewBusinessDays")
    return days if valid_days(days) else None


def due_date(received: date | None, rt: ReviewTime) -> date | None:
    """The received (Pacific) date + the review time; None without a received date."""
    if received is None:
        return None
    if rt.unit == BUSINESS:
        return add_business_days(received, rt.days)
    return received + timedelta(days=rt.days)


def header_words(rt: ReviewTime) -> str:
    """"+7 days", "+21 business days" (singular for 1)."""
    noun = "business day" if rt.unit == BUSINESS else "day"
    return f"+{rt.days} {noun}{'' if rt.days == 1 else 's'}"


def due_header(rt: ReviewTime) -> str:
    """The INC 3 log's due column header: "Due (+7 days)" (today's) / "Due (+5 business days)"."""
    return f"Due ({header_words(rt)})"


def to_json(kind: str, rt: ReviewTime) -> dict:
    """The settings route's answer; submittals in business days also carry
    `reviewBusinessDays` (read by the previous release's frontend)."""
    out = {"days": rt.days, "unit": rt.unit, "saved": rt.saved}
    if kind == "submittal" and rt.unit == BUSINESS:
        out["reviewBusinessDays"] = rt.days
    return out


def to_meta(rt: ReviewTime) -> dict:
    """RFI view rows' `meta.reviewTime` (the INC 3 log export's due header)."""
    return {"days": rt.days, "unit": rt.unit, "saved": rt.saved, "header": due_header(rt)}


# ---------------------------------------------------------------- "Overdue by"
#
# Which of the two due dates counts for "overdue" (the response dashboard and the "Engr"
# tally): "NYA due (calculated)" (`REVIEW` = Received by NYA + the review time above) or
# "Due (ACC)" (`ACC` = what the portal says). One project setting in app_config
# `overdue_by` (an RFI view context input). Unset = `ACC`, today's behaviour for every
# existing project; a new project is created with `REVIEW` (`app.create_project`).

OVERDUE_BY_KEY = "overdue_by"
REVIEW, ACC = "review_time", "acc"
OVERDUE_BY = (REVIEW, ACC)
OVERDUE_BY_DEFAULT = ACC
NEW_PROJECT_OVERDUE_BY = REVIEW


def overdue_by(value) -> str:
    """A stored `overdue_by` value -> `REVIEW` | `ACC` (unset / invalid = `ACC`)."""
    return value if value in OVERDUE_BY else OVERDUE_BY_DEFAULT


def read_overdue_by(store, project_id: str) -> str:
    return overdue_by(store.get_config(project_id, OVERDUE_BY_KEY))
