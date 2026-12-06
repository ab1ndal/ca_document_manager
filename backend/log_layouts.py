"""Log layouts: the Excel log formats a project can export to and preset as NYA columns
(pure, no I/O; docs/superpowers/specs/2026-12-04-internal-columns-design.md, hardening round 3
"Log layouts per project"). One entry per known format; a project offers a layout only when
its config `log_layouts` lists it (absent = the INC 3 log, so the live export never
disappears; new projects are written `[]`)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from backend.store import fold_name

log = logging.getLogger(__name__)

CONFIG_KEY = "log_layouts"
YN_SUFFIX = "(Y/N)"
# the INC 3 log column the server fills with a guess, marked "suggested" (`inc3_log`)
SUGGESTED_COLUMN = "INFO/NMA/ACD/RFI"
_CRITICAL = "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)"
_SPLIT = re.compile(r"[,\s]+")


@dataclass(frozen=True)
class LogLayout:
    id: str
    name: str                     # "INC 3 log" (button: "Export for INC 3 log")
    description: str              # setup and the preset dialog
    headers: tuple[str, ...]      # the workbook headers in order
    team: dict                    # header -> {type, options?}: columns only the team fills
    overridable: dict             # header -> {type, options?}: a team value wins over the server's
    extra: tuple[dict, ...]       # preset-only columns not in the layout ({name, type, options})


def _choice(*labels: str) -> dict:
    return {"type": "choice", "options": [{"label": label} for label in labels]}


INC3_LOG = LogLayout(
    id="inc3-log",
    name="INC 3 log",
    description="UCSF's INC 3 RFI log format",
    headers=(
        "Hot RFIs", "RFI Number", "Description", "Detail Ref", "SEQ", "Trade Partner",
        "RFI Rec'd", "Due (+7 days)", "Due (ACC)", "Returned", "Days Held", _CRITICAL,
        "Response", "Engr", "SSK#", "version", "Addl Notes", "Drawing / Spec Impact",
        "INFO/NMA/ACD/RFI", "CCD #", "NMA/ACD #",
    ),
    team={
        "Hot RFIs": {"type": "text"},
        "Detail Ref": {"type": "text"},
        _CRITICAL: {"type": "yesno"},
        "version": {"type": "text"},
        "Addl Notes": {"type": "notes"},
        "Drawing / Spec Impact": {"type": "text"},
    },
    overridable={
        SUGGESTED_COLUMN: _choice("INFO", "NMA", "ACD", "RFI"),
        "Engr": {"type": "text"},
    },
    extra=(
        {"name": "Status of NMA/ ACD", "type": "text"},
        {"name": "NYA status", **_choice(
            "Ready for PM review", "DPOR Reviewed. Needs follow up.",
            "DPOR Reviewed. Ready to be uploaded.", "Reviewed with draft response, pending SN",
            "Response Submitted")},
    ),
)

LAYOUTS: dict[str, LogLayout] = {INC3_LOG.id: INC3_LOG}
DEFAULT_LAYOUT_IDS = (INC3_LOG.id,)  # a project without the setting (existing projects)


def project_layouts(config_value) -> list[LogLayout]:
    """The layouts a project turned on: None (no setting) -> the INC 3 log; unknown ids are
    ignored (logged)."""
    ids = DEFAULT_LAYOUT_IDS if config_value is None else config_value
    if not isinstance(ids, (list, tuple)):
        log.warning("log_layouts setting is not a list: %r", ids)
        return []
    out = []
    for lid in ids:
        if lid in LAYOUTS:
            out.append(LAYOUTS[lid])
        else:
            log.warning("unknown log layout %r ignored", lid)
    return out


def _preset_name(header: str) -> str:
    """The NYA column name for a header: the "(Y/N)" suffix is left out (the match rule
    accepts the name without it; the full header is longer than a column name may be)."""
    if header.endswith(YN_SUFFIX):
        return header[: -len(YN_SUFFIX)].rstrip()
    return header


def preset_columns(layout: LogLayout) -> list[dict]:
    """The layout's team, team-or-server and extra columns, in header order then the extras:
    [{name, type, options}] (options without ids: new columns get theirs)."""
    out = []
    for header in layout.headers:
        spec = layout.team.get(header) or layout.overridable.get(header)
        if spec is not None:
            out.append({"name": _preset_name(header), "type": spec["type"],
                        "options": [dict(o) for o in spec.get("options", [])]})
    for spec in layout.extra:
        out.append({"name": spec["name"], "type": spec["type"],
                    "options": [dict(o) for o in spec.get("options", [])]})
    return out


def _matches(header: str, name: str) -> bool:
    folded = fold_name(name)
    if folded == fold_name(header):
        return True
    return header.endswith(YN_SUFFIX) and folded == fold_name(_preset_name(header))


def match_log_columns(layout: LogLayout, columns: list[dict]) -> dict:
    """{"mapping": {header: {"key": "nya:<id>"} | {"ambiguous": [names]}}, "notInLayout":
    [names]} over the view's listable, non-archived NYA columns ({key, name}); only team and
    team-or-server headers are mapped; a header with no match is absent."""
    mapped = [h for h in layout.headers if h in layout.team or h in layout.overridable]
    mapping: dict = {}
    used: set[str] = set()
    for header in mapped:
        hits = [c for c in columns if _matches(header, c["name"])]
        used.update(c["key"] for c in hits)
        if len(hits) == 1:
            mapping[header] = {"key": hits[0]["key"]}
        elif hits:
            mapping[header] = {"ambiguous": [c["name"] for c in hits]}
    return {"mapping": mapping,
            "notInLayout": [c["name"] for c in columns if c["key"] not in used]}


def _initials(text) -> set[str]:
    return {t for t in _SPLIT.split(str(text or "").strip().upper()) if t}


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def merge_team_value(header: str, layout: LogLayout, team_display, server_value) -> dict:
    """The override rule, once: {"value", "suggested", "note"}. Team headers: the team value
    (or blank). Team-or-server headers: a non-blank team value wins and carries no suggested
    mark; a blank one keeps the server's value (marked suggested for the server's guessed
    column, as today). "Engr": a team value whose initials differ from the response tag's
    (non-blank) is noted."""
    if header in layout.team:
        return {"value": None if _blank(team_display) else team_display, "suggested": False,
                "note": None}
    if header not in layout.overridable:
        return {"value": server_value, "suggested": False, "note": None}
    if _blank(team_display):
        return {"value": server_value,
                "suggested": header == SUGGESTED_COLUMN and not _blank(server_value),
                "note": None}
    note = None
    if (header == "Engr" and not _blank(server_value)
            and _initials(team_display) != _initials(server_value)):
        note = f"Engr: team says {team_display}, the response tag says {server_value}"
    return {"value": team_display, "suggested": False, "note": note}
