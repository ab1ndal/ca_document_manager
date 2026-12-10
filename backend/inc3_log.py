"""The "Export for INC 3 log": one row of the team's master sheet per RFI (pure helpers).

The master sheet's RFIs tab columns, in order, are `COLUMNS`. Dates are Pacific calendar dates
("YYYY-MM-DD"; the frontend writes real Excel dates). Columns left to team judgement are blank.
The Trade Partner and CCD custom fields are found per project by name (`log_fields`); a column
whose field is missing or ambiguous is blank and named in the row's `_blank` (column -> why),
which the export shows as a warning (never a silent blank).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from backend.log_layouts import INC3_LOG, SUGGESTED_COLUMN  # noqa: F401 (re-export)
from backend.named_fields import CCD_NUMBERS, TRADE_PARTNER, NamedField, find_field
from backend.review_time import DEFAULTS as REVIEW_TIME_DEFAULTS
from backend.review_time import ReviewTime, due_date
from backend.rfi_columns import parse_ts
from backend.rfi_rounds import round_label

PT = ZoneInfo("America/Los_Angeles")
# the due column's key in a log row: the master sheet's header slot, whatever the project's
# RFI review time (`review_time`, default 7 calendar days); the export writes the header from
# the rows' `meta.reviewTime` (`review_time.due_header`)
DUE_COLUMN = "Due (+7 days)"

# the master sheet's headers live in the log layout (`log_layouts`, the one definition of
# the format); re-exported here for existing imports
COLUMNS = INC3_LOG.headers
DATE_COLUMNS = ("RFI Rec'd", DUE_COLUMN, "Due (ACC)", "Returned")

_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<\s*(br|/p|/div|/li)\s*/?\s*>", re.I)
_INITIALS = re.compile(r"^\s*\[\s*([A-Z]{2,3})(?![A-Za-z0-9])")
_SEQ = re.compile(r"\bseq\.?\s*#?\s*(\d+[A-Za-z]?)\b", re.I)
_IDENT = re.compile(r"^0*(\d+)(.*)$")
_ACD = re.compile(r"(?<![A-Za-z])(no\s+)?ACD\s+required\b", re.I)
_NMA = re.compile(r"(?<![A-Za-z])NMA(?![A-Za-z])")
_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def _ts(value) -> datetime | None:
    try:
        return parse_ts(value)
    except (TypeError, ValueError):
        return None


def pt_date(value) -> date | None:
    at = _ts(value) if not isinstance(value, datetime) else value
    return at.astimezone(PT).date() if at is not None else None


def calendar_date(value) -> date | None:
    """A date-only ACC value (stored as midnight UTC): the UTC calendar day, as the UI shows."""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def rfi_number(ident) -> str:
    """"00316.1" -> "316.1", "05887" -> "5887" (the sheet's style)."""
    text = str(ident or "").strip()
    m = _IDENT.match(text)
    return f"{int(m.group(1))}{m.group(2)}" if m else text


def plain_text(text) -> str:
    """Response text without HTML tags/entities; line breaks kept."""
    if not text:
        return ""
    out = _BR.sub("\n", str(text))
    out = html.unescape(_TAG.sub("", out))
    lines = [" ".join(line.split()) for line in out.replace("\r", "").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def engineer_initials(text) -> str:
    """Initials from the response tag: "[JB w/ DPOR SN, 10/09/2025]" -> "JB"."""
    m = _INITIALS.match(plain_text(text))
    return m.group(1) if m else ""


def _responses(data: dict, user_id) -> list[dict]:
    from backend.rfi_rules import answer_ids

    ids = answer_ids(user_id)
    if not ids:
        return []
    out = [r for r in data.get("responses") or []
           if isinstance(r, dict) and r.get("createdBy") in ids and _ts(r.get("createdAt"))]
    return sorted(out, key=lambda r: _ts(r.get("createdAt")))


nya_responses = _responses  # public: NYA's responses, oldest `createdAt` first


def responses_by_any(data: dict, user_ids) -> list[dict]:
    """Responses by any of `user_ids` (e.g. NYA's current and earlier ACC accounts), oldest
    `createdAt` first."""
    ids = {u for u in user_ids or () if u}
    if not ids:
        return []
    out = [r for r in data.get("responses") or []
           if isinstance(r, dict) and r.get("createdBy") in ids and _ts(r.get("createdAt"))]
    return sorted(out, key=lambda r: _ts(r.get("createdAt")))


def first_response_at(data: dict, received: datetime | None,
                      user_id: str | None) -> datetime | None:
    """First response by `user_id` (NYA) created at/after `received` (any, when `received` is
    None); None when there is none."""
    for r in _responses(data, user_id):
        at = _ts(r.get("createdAt"))
        if received is None or at >= received:
            return at
    return None


def nya_rounds(data: dict, received: datetime | None, user_id: str | None) -> int:
    """How many responses NYA (`user_id`) wrote at/after `received` (all of them when
    `received` is None): the rounds the export's one row per RFI folds together. Reads only
    the row's `responses`."""
    return sum(1 for r in _responses(data, user_id)
               if received is None or _ts(r.get("createdAt")) >= received)


def rounds_note(n: int) -> str | None:
    """The "RFI Number" note of an RFI NYA answered `n` > 1 times (else None)."""
    if n <= 1:
        return None
    return (f"NYA answered this RFI {n} times: RFI Rec'd and Returned are from the first "
            "round, Response and Engr from the latest.")


def round_note(n: int) -> str | None:
    """The note of a review round NYA answered `n` > 1 times inside the round (else None)."""
    if n <= 1:
        return None
    return (f"NYA answered this round {n} times: Returned is the first answer, Response and "
            "Engr the latest.")


def returned_at(data: dict, received: datetime | None, user_id: str | None) -> datetime | None:
    """First response by `user_id` (NYA) created at/after `received`, else `answeredAt`."""
    return first_response_at(data, received, user_id) or _ts(data.get("answeredAt"))


def response_text(data: dict, user_id: str | None) -> str:
    """NYA's latest response text, else the official response."""
    mine = _responses(data, user_id)
    if mine:
        latest = max(mine, key=lambda r: (_ts(r.get("updatedAt")) or _ts(r.get("createdAt"))))
        text = plain_text(latest.get("text"))
        if text:
            return text
    return plain_text(data.get("officialResponse"))


def seq_text(locations, title) -> str:
    """SEQ numbers from location names ("… › SEQ 32" -> "32"), else from the title."""
    found: list[str] = []
    for name in locations if isinstance(locations, list) else []:
        found.extend(_SEQ.findall(str(name or "")))
    if not found:
        found = _SEQ.findall(str(title or ""))
    return ", ".join(dict.fromkeys(s.upper() for s in found))


def ssk_text(names) -> str:
    """Attachment names containing "SSK" (extension dropped)."""
    out = [_EXT.sub("", str(n).strip()) for n in names or [] if "ssk" in str(n).lower()]
    return ", ".join(dict.fromkeys(n for n in out if n))


def suggest_type(text) -> str:
    """"ACD" when the response says "ACD required" (not "No ACD required"); "NMA" when it
    mentions NMA; else ""."""
    plain = plain_text(text)
    if any(not m.group(1) for m in _ACD.finditer(plain)):
        return "ACD"
    if _NMA.search(plain):
        return "NMA"
    return ""


def split_ccd(value) -> tuple[str, str]:
    """The "CCD #, NMA/ACD #" attribute text -> (CCD #, NMA/ACD #)."""
    text = str(value or "").strip()
    if not text or text == "-":
        return "", ""
    parts = [p.strip() for p in re.split(r"[,;]", text) if p.strip()]
    if len(parts) == 2:
        return parts[0], parts[1]
    if len(parts) == 1 and re.search(r"\b(NMA|ACD)\b", parts[0], re.I) \
            and not re.search(r"\bCCD\b", parts[0], re.I):
        return "", parts[0]
    return text, ""


@dataclass(frozen=True)
class LogFields:
    """The custom fields the log reads, found by name in the project's catalog."""
    trade_partner: NamedField
    ccd_numbers: NamedField

    def blank(self) -> dict[str, str]:
        """Column -> why it is blank, for every column whose field was not found."""
        out: dict[str, str] = {}
        for found, columns in ((self.trade_partner, ("Trade Partner",)),
                               (self.ccd_numbers, ("CCD #", "NMA/ACD #"))):
            why = found.describe()
            if why:
                out.update(dict.fromkeys(columns, why))
        return out


def log_fields(catalog) -> LogFields:
    """The project's Trade Partner and "CCD #, NMA/ACD #" fields (by name, `named_fields`)."""
    return LogFields(find_field(catalog, TRADE_PARTNER), find_field(catalog, CCD_NUMBERS))


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _window(data: dict, start: datetime | None, end: datetime | None) -> dict:
    """`data` with only the responses created in `[start, end)` (a review round's)."""
    def inside(r) -> bool:
        at = _ts(r.get("createdAt")) if isinstance(r, dict) else None
        return at is not None and (start is None or at >= start) and (end is None or at < end)
    return {**data, "responses": [r for r in data.get("responses") or [] if inside(r)]}


def log_row(row: dict, *, user_id: str | None, received: datetime | None,
            attachment_names, fields: LogFields,
            review_time: ReviewTime | None = None, round_no: int | None = None,
            round_start: datetime | None = None, round_end: datetime | None = None,
            responses: list | None = None, answer_unknown: bool = False) -> dict:
    """One sheet row. `row` is the flattened view row with the raw RFI fields (responses,
    answeredAt, officialResponse, dueDate, locations as names, custom attributes as labels);
    `received` is the "received by NYA" time (activity log, else openedAt/createdAt);
    `fields`: the project's custom fields the log reads (`log_fields`); `review_time`: the
    project's RFI review time for the due column (None = the default, 7 calendar days).
    A review round's row (`round_no`, a reopened RFI, `rfi_rounds`): the RFI's `responses`
    cut to the round's window `[round_start, round_end)` (Returned, Response, Engr and the
    answered-twice note read only the round's), the RFI Number "4487.1 (reopened)" from round
    2 on; an earlier round's row has no ACC answer date or official response (blanked on the
    row). `answer_unknown`: the current round only the sync saw (not confirmed by the
    activity log, `RoundView.answer_unknown`): no NYA response counts in it yet (Returned,
    Response, Engr blank, as "Responded by NYA"; ACC's answeredAt / officialResponse too)."""
    if round_no is not None:
        row = _window({**row, "responses": responses if responses is not None
                       else row.get("responses")}, round_start, round_end)
        if answer_unknown:  # nor ACC's answer date / official response (an earlier answer)
            row = {**row, "responses": [], "answeredAt": None, "officialResponse": None}
    rec = pt_date(received)
    returned = pt_date(returned_at(row, received, user_id))
    text = response_text(row, user_id)
    ccd_key, trade_key = fields.ccd_numbers.key, fields.trade_partner.key
    ccd, nma = split_ccd(row.get(ccd_key)) if ccd_key else ("", "")
    trade = row.get(trade_key) if trade_key else None
    out = {c: "" for c in COLUMNS}
    out.update({
        "RFI Number": (rfi_number(row.get("customIdentifier")) if not round_no
                       else round_label(rfi_number(row.get("customIdentifier")), round_no)),
        "Description": str(row.get("title") or ""),
        "SEQ": seq_text(row.get("locations"), row.get("title")),
        # an unnamed option shows as such ("Unnamed option 2"): a blank would read as "none"
        "Trade Partner": "" if trade is None else str(trade),
        "RFI Rec'd": _iso(rec),
        DUE_COLUMN: _iso(due_date(rec, review_time or REVIEW_TIME_DEFAULTS["rfi"])),
        "Due (ACC)": _iso(calendar_date(row.get("dueDate"))),
        "Returned": _iso(returned),
        "Days Held": (returned - rec).days if rec and returned else None,
        "Response": text,
        "Engr": engineer_initials(text),
        "SSK#": ssk_text(attachment_names),
        SUGGESTED_COLUMN: suggest_type(text),
        "CCD #": ccd,
        "NMA/ACD #": nma,
    })
    out["_suggested"] = [SUGGESTED_COLUMN] if out[SUGGESTED_COLUMN] else []
    out["_blank"] = fields.blank()
    out["_rounds"] = rounds = nya_rounds(row, received, user_id)
    note = rounds_note(rounds) if not round_no else round_note(rounds)
    if note is not None:
        out["_roundsNote"] = note
    return out
