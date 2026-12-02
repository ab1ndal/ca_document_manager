"""The "Export for INC 3 log": one row of the team's master sheet per RFI (pure helpers).

The master sheet's RFIs tab columns, in order, are `COLUMNS`. Dates are Pacific calendar dates
("YYYY-MM-DD"; the frontend writes real Excel dates). Columns left to team judgement are blank.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from backend.rfi_columns import parse_ts

PT = ZoneInfo("America/Los_Angeles")
TRADE_PARTNER_ATTR = "20860698-83f4-4cd7-9268-12a26b829820"
CCD_NUMBER_ATTR = "eb5a579a-543a-4241-ac84-c12be28a7d67"
DUE_OFFSET = timedelta(days=7)

COLUMNS = (
    "Hot RFIs", "RFI Number", "Description", "Detail Ref", "SEQ", "Trade Partner", "RFI Rec'd",
    "Due (+7 days)", "Due (ACC)", "Returned", "Days Held",
    "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)",
    "Response", "Engr", "SSK#", "version", "Addl Notes", "Drawing / Spec Impact",
    "INFO/NMA/ACD/RFI", "CCD #", "NMA/ACD #",
)
DATE_COLUMNS = ("RFI Rec'd", "Due (+7 days)", "Due (ACC)", "Returned")
SUGGESTED_COLUMN = "INFO/NMA/ACD/RFI"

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


def _responses(data: dict, user_id: str | None) -> list[dict]:
    if not user_id:
        return []
    out = [r for r in data.get("responses") or []
           if isinstance(r, dict) and r.get("createdBy") == user_id and _ts(r.get("createdAt"))]
    return sorted(out, key=lambda r: _ts(r.get("createdAt")))


def returned_at(data: dict, received: datetime | None, user_id: str | None) -> datetime | None:
    """First response by `user_id` (NYA) created at/after `received`, else `answeredAt`."""
    for r in _responses(data, user_id):
        at = _ts(r.get("createdAt"))
        if received is None or at >= received:
            return at
    return _ts(data.get("answeredAt"))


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


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def log_row(row: dict, *, user_id: str | None, received: datetime | None,
            attachment_names) -> dict:
    """One sheet row. `row` is the flattened view row with the raw RFI fields (responses,
    answeredAt, officialResponse, dueDate, locations as names, custom attributes as labels);
    `received` is the "received by NYA" time (activity log, else openedAt/createdAt)."""
    rec = pt_date(received)
    returned = pt_date(returned_at(row, received, user_id))
    text = response_text(row, user_id)
    ccd, nma = split_ccd(row.get(CCD_NUMBER_ATTR))
    trade = row.get(TRADE_PARTNER_ATTR)
    out = {c: "" for c in COLUMNS}
    out.update({
        "RFI Number": rfi_number(row.get("customIdentifier")),
        "Description": str(row.get("title") or ""),
        "SEQ": seq_text(row.get("locations"), row.get("title")),
        # an unnamed option shows as such ("Unnamed option 2"): a blank would read as "none"
        "Trade Partner": "" if trade is None else str(trade),
        "RFI Rec'd": _iso(rec),
        "Due (+7 days)": _iso(rec + DUE_OFFSET) if rec else None,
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
    return out
