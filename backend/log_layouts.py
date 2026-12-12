"""Log layouts: the Excel log formats a project can export to and preset as NYA columns
(pure, no I/O; docs/superpowers/specs/2026-12-04-internal-columns-design.md, hardening round 3
"Log layouts per project"). One entry per known format; a project offers a layout only when
its config `log_layouts` lists it (absent = the INC 3 log, so the live export never
disappears; new projects are written `[]`).

Each layout belongs to one document kind (`item_kind`): an RFI view offers only RFI layouts, a
submittal view only submittal ones (submittals plan Task 13). `log_layouts` stays a plain list
of ids of every kind (a release that predates kinds reads it unchanged); the review days of a
layout with a "Due (+N days)" column live under their own key, `log_review_days`."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from backend.item_kinds import ALL_KINDS
from backend.store import fold_name

log = logging.getLogger(__name__)

CONFIG_KEY = "log_layouts"
REVIEW_DAYS_KEY = "log_review_days"
REVIEW_DAYS_MIN, REVIEW_DAYS_MAX = 1, 90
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
    item_kind: str = "rfi"        # the document kind whose views offer it
    review_days_default: int | None = None  # its "Due (+N days)" column's N (None: no such column)
    # header -> {type}: mapped only to an NYA column of that type, which then always wins, also
    # when blank (a person's choice); never a preset column (the project's column, with its
    # auto-fill rule). Unmapped: the server's value as before.
    column_wins: dict = field(default_factory=dict)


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
    # the sketches: the view's SSK# Files column (auto-filled from ACC attachments) wins
    column_wins={"SSK#": {"type": "files"}},
)

# UCSF's INC 3 log, sheet "Submittals" (header row 7). The NYA columns are the team's own, matched
# by name; "Due (+N business days)" is "Received by NYA" + the project's NYA review time
# (`submittal_revisions.REVIEW_DAYS_KEY`, business days), the rows' `nyaReviewDue`.
SUBMITTAL_LOG = LogLayout(
    id="inc3-submittals",
    name="Submittals log",
    description="UCSF's INC 3 Submittals log format",
    headers=(
        "Submittal No.", "Spec No.", "version", "Priority", "Description", "Rec'd",
        "Due (+21 business days)", "Due (ACC)", "Returned", "Days Held", "Approval Response",
        "Addl Notes", "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
    ),
    team={
        "Addl Notes": {"type": "notes"},
        "Bluebeam Studio": {"type": "text"},
        "Engr": {"type": "text"},
        "Drawing/ Spec Impact": {"type": "text"},
        "INFO/NMA/ ACD": _choice("INFO", "NMA", "ACD"),
    },
    overridable={},
    extra=(),
    item_kind="submittal",
    review_days_default=None,  # the project's NYA review time, not `log_review_days`
)

LAYOUTS: dict[str, LogLayout] = {INC3_LOG.id: INC3_LOG, SUBMITTAL_LOG.id: SUBMITTAL_LOG}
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


def layouts_of_kind(kind: str) -> list[LogLayout]:
    """Every known layout of one document kind, in `LAYOUTS` order."""
    return [lay for lay in LAYOUTS.values() if lay.item_kind == kind]


def view_layouts(config_value, kind: str) -> list[LogLayout]:
    """The layouts a view of `kind` offers: the project's (`project_layouts`) of that kind
    (absent setting: the INC 3 log for RFI views, none for other kinds)."""
    return [lay for lay in project_layouts(config_value) if lay.item_kind == kind]


def replace_kind_ids(current: list[str], kind: str, ids: list[str]) -> list[str]:
    """The stored id list with `kind`'s ids replaced by `ids` (deduplicated) and every other
    kind's kept; grouped by kind in `item_kinds.ALL_KINDS` order (RFI first), so re-saving the
    same choice writes the same list."""
    out: list[str] = []
    for k in ALL_KINDS:
        chosen = ids if k == kind else [i for i in current if LAYOUTS[i].item_kind == k]
        out.extend(i for i in dict.fromkeys(chosen) if i in LAYOUTS and i not in out)
    return out


def valid_review_days(value) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and REVIEW_DAYS_MIN <= value <= REVIEW_DAYS_MAX)


def review_days(config_value, layout_id: str) -> int:
    """A layout's review days from the `log_review_days` setting (`{layout id: days}`); an
    absent, unusable or out-of-range entry -> the layout's default (21)."""
    lay = LAYOUTS.get(layout_id)
    default = (lay.review_days_default if lay is not None else None) or 21
    value = config_value.get(layout_id) if isinstance(config_value, dict) else None
    return value if valid_review_days(value) else default


# The app's name of a log header's column where they differ: "Detail Ref" is only the Excel
# header; the app's column is the project-wide "Reference detail" (autofill spec, decision 3).
PRESET_NAMES = {"Detail Ref": "Reference detail"}


def _preset_name(header: str) -> str:
    """The NYA column name for a header (`PRESET_NAMES`, else the header): the "(Y/N)" suffix
    is left out (the match rule accepts the name without it; the full header is longer than a
    column name may be)."""
    if header in PRESET_NAMES:
        return PRESET_NAMES[header]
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


# Other names a team column may carry for a header (folded like any name). "Engineer assigned"
# is the project-wide Person column that replaces the log's "Engr"; a view with both columns is
# ambiguous (named in the export's warning), never a silent pick.
HEADER_ALIASES: dict[str, tuple[str, ...]] = {"Engr": ("Engineer assigned",),
                                              "Detail Ref": ("Reference detail",)}


def _matches(header: str, name: str) -> bool:
    folded = fold_name(name)
    if folded == fold_name(header):
        return True
    if any(folded == fold_name(alias) for alias in HEADER_ALIASES.get(header, ())):
        return True
    return header.endswith(YN_SUFFIX) and folded == fold_name(_preset_name(header))


def alias_covered(layout: LogLayout, columns: list[dict]) -> set[str]:
    """Preset column names already covered by a column under another name (`HEADER_ALIASES`,
    e.g. "Engineer assigned" for "Engr"): adding the layout's columns skips them, so a view
    never gets an "Engr" Text column next to the Person one (which would make Engr ambiguous)."""
    out = set()
    for header, aliases in HEADER_ALIASES.items():
        if header not in layout.team and header not in layout.overridable:
            continue
        folded = {fold_name(a) for a in aliases}
        if any(fold_name(c["name"]) in folded for c in columns):
            out.add(_preset_name(header))
    return out


def match_log_columns(layout: LogLayout, columns: list[dict]) -> dict:
    """{"mapping": {header: {"key": "nya:<id>"} | {"ambiguous": [names]}}, "notInLayout":
    [names]} over the view's listable, non-archived NYA columns ({key, name, type?}); team,
    team-or-server and column-wins headers are mapped (a column-wins header only to a column
    of its type); a header with no match is absent."""
    mapped = [h for h in layout.headers if h in layout.team or h in layout.overridable
              or h in layout.column_wins]
    mapping: dict = {}
    used: set[str] = set()
    for header in mapped:
        want = (layout.column_wins.get(header) or {}).get("type")
        hits = [c for c in columns if _matches(header, c["name"])
                and (want is None or c.get("type") == want)]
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
