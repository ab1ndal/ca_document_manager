"""Build docs/gantt/features-gantt.xlsx: the feature Gantt chart of CA Document Manager v2.

Maintain: edit FEATURES below (one row per feature), then run
    python docs/gantt/build_gantt.py
Dates of done work come from git (branch first commit -> merge); planned rows are estimates.
"""
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

OUT = Path(__file__).with_name("features-gantt.xlsx")
D = date.fromisoformat

STATUSES = ["Live", "Merged (release/next2)", "Built, switched off", "In progress", "Waiting on user", "Planned", "Blocked"]
# (phase, feature, area, branch / PR, migration, status, start, end, notes)
FEATURES = [
    ("Foundation", "v2 core: FastAPI, Postgres store, Entra sign-in", "Backend", "v2", "1-3", "Live", "2026-11-25", "2026-11-25", "Tag v2.0.0 live 2026-12-02"),
    ("Foundation", "Projects, roles, setup page (piece 1)", "Full stack", "v2", "4-9", "Live", "2026-11-30", "2026-12-01", ""),
    ("Foundation", "Field catalog (piece 2)", "Full stack", "v2", "", "Live", "2026-12-01", "2026-12-01", ""),
    ("Foundation", "Condition builder + saved views (piece 3)", "Full stack", "v2", "", "Live", "2026-12-01", "2026-12-01", ""),
    ("Foundation", "Highlights editor (piece 4)", "Full stack", "v2", "10", "Live", "2026-12-01", "2026-12-01", ""),
    ("Foundation", "Names from history, unnamed fields", "Backend", "v2", "", "Live", "2026-12-01", "2026-12-01", ""),
    ("Foundation", "Backfill history + Find RFI", "Full stack", "v2", "", "Live", "2026-12-02", "2026-12-02", ""),
    ("Foundation", "Closed RFIs rollout (groups, NYA mark)", "Full stack", "release/closed-rfis", "12-16", "Live", "2026-12-02", "2026-12-03", ""),
    ("Foundation", "View latency: pre-warm, incremental builds", "Backend", "perf/*", "", "Live", "2026-12-03", "2026-12-04", ""),
    ("Foundation", "Quality waves 1a/1b/3 (ACC robustness, a11y, CI)", "Full stack", "wave/*", "", "Live", "2026-12-03", "2026-12-04", ""),
    ("Foundation", "Deploy from main (PRs #1-#3)", "Ops", "PR #1-#3", "", "Live", "2026-12-04", "2026-12-04", ""),
    ("Release 2026-12", "1/8 Small batch", "Full stack", "PR #4", "17", "Live", "2026-12-05", "2026-12-05", "Deployed healthy"),
    ("Release 2026-12", "2/8 Retire legacy A", "Full stack", "PR #5", "", "Live", "2026-12-05", "2026-12-05", ""),
    ("Release 2026-12", "3/8 Retire legacy B0+B1", "Full stack", "PR #6", "", "Live", "2026-12-05", "2026-12-05", ""),
    ("Release 2026-12", "4/8 Retire legacy C1+C2", "Full stack", "PR #7", "", "Live", "2026-12-05", "2026-12-05", ""),
    ("Release 2026-12", "5/8 Retire legacy C3 (real-sync check)", "Backend", "PR #8", "", "Live", "2026-12-07", "2026-12-07", "Real-sync check identical"),
    ("Release 2026-12", "6/8 Retire legacy B2+D1", "Full stack", "PR #18", "", "Live", "2026-12-07", "2026-12-07", ""),
    ("Release 2026-12", "7/8 Internal (NYA) columns", "Full stack", "PR #10", "18", "Live", "2026-12-04", "2026-12-07", ""),
    ("Release 2026-12", "8a Instrumentation + admin portal + dashboard", "Full stack", "PR #11", "19-20", "Live", "2026-12-05", "2026-12-07", "Deployed 2026-12-07"),
    ("Release 2026-12", "8b User answers (sentence case, hints, export...)", "Full stack", "PR #12", "", "Live", "2026-12-05", "2026-12-07", "Deployed 2026-12-07"),
    ("Release 2026-12", "8c Submittals view", "Full stack", "PR #13", "22-23", "Live", "2026-12-05", "2026-12-07", "Enabled for UCSF 2026-12-07; full sync run 83"),
    ("Release 2026-12", "8d Cell lock + live updates", "Full stack", "PR #14", "24", "Live", "2026-12-05", "2026-12-06", "LIVE_UPDATES default on"),
    ("Release 2026-12", "8e People directory (firm list from Entra)", "Full stack", "PR #15", "25", "Live", "2026-12-05", "2026-12-06", "CSV until IT grants User.Read.All"),
    ("Release 2026-12", "8f Submittals rows per revision", "Full stack", "PR #16", "26", "Live", "2026-12-05", "2026-12-07", "On with submittals (UCSF)"),
    ("Release 2026-12", "Release checks: full PG suite + timing set", "QA", "release/next2", "", "Live", "2026-12-07", "2026-12-07", "PG 5320 passed; 1 stale test fixed (6d6cfbf)"),
    ("Release 2026-12", "Dependency upgrades phase 1-2 (patches, fastapi/starlette)", "Ops", "chore/deps-phase2", "", "Live", "2026-12-04", "2026-12-05", "pip-audit clean"),
    ("Release 2026-12", "Dependency upgrades phase 3a + vite 8", "Ops", "PR #17", "", "Live", "2026-12-07", "2026-12-07", ""),
    ("Next", "Dependency majors: ag-grid 36, lucide 1.x", "Frontend", "chore/deps-phase3", "", "Planned", "2026-12-08", "2026-12-09", "One at a time"),
    ("Next", "eslint 10 + react-hooks 7.1 (22 effect refactors)", "Frontend", "", "", "Planned", "2026-12-10", "2026-12-11", "Lint only; no runtime impact"),
    ("Release 2026-12", "PRs 8a-8g to main (deploy)", "Ops", "PR #11-#17", "", "Live", "2026-12-07", "2026-12-07", "Migrations 19-26 live"),
    ("Release 2026-12", "Submittals Task 0 live probe + adapter fixes", "Backend", "PR #19", "", "Live", "2026-12-07", "2026-12-07", "2,969 items read, 0 duplicates"),
    ("Next", "Submittals Task 14 switch-on", "Ops", "main", "", "In progress", "2026-12-07", "2026-12-09", "Enabled + full sync done; user: NYA company/role, Submittals log, base columns"),
    ("Next", "Graph User.Read.All consent (people sync)", "Ops", "", "", "Blocked", "2026-12-07", "2026-12-11", "Needs IT admin consent"),
    ("Release 2026-12", "NYA editor closed by late grid updates + flaky grid tests", "Frontend", "PR #24", "", "Live", "2026-12-07", "2026-12-07", ""),
    ("Release 2026-12", "INC 3 log Engr from \"Engineer assigned\"", "Backend", "PR #26", "", "Live", "2026-12-07", "2026-12-07", "Engineer assigned on INC 1-6"),
    ("Release 2026-12", "Export: Needs review follows highlight", "Frontend", "PR #20", "", "Live", "2026-12-07", "2026-12-07", ""),
    ("Release 2026-12", "Unlisted-RFIs notice in the pre-warm", "Backend", "PR #22", "", "Live", "2026-12-07", "2026-12-07", "Cold 1.5 s -> warm 0.1 ms"),
    ("Release 2026-12", "#53 Co-reviewer RFI NYA answered -> Open, with others", "Backend", "PR #28", "27", "Live", "2026-12-07", "2026-12-07", "0 RFIs move today (live-copy proof); regroup at first sync"),
    ("Next", "#55 Earlier NYA ACC accounts count as NYA's", "Full stack", "", "", "Waiting on user", "2026-12-08", "2026-12-11", "User names the accounts"),
    ("Next", "Excel log import (one log at a time)", "Full stack", "", "", "Planned", "2026-12-14", "2026-12-18", "After people directory; needs UCSF column mapping"),
    ("Next", "Setup flow (wave 2): source, side rail, document types on/off, review time, submittal export, sync status line", "Full stack", "feat/setup-flow", "", "In progress", "2026-12-08", "2026-12-09", "2.3.0 built; PR to main pending (#3-6, #11-13)"),
    ("Next", "Multi-source intake (Procore, email/PDF, Excel)", "Full stack", "", "", "Planned", "2026-12-21", "2027-01-08", "Own plan; dates are a placeholder"),
]

FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
STATUS_COLORS = {
    "Live": "2E7D32",
    "Merged (release/next2)": "1565C0",
    "Built, switched off": "6A1B9A",
    "In progress": "00897B",
    "Waiting on user": "EF6C00",
    "Planned": "90A4AE",
    "Blocked": "C62828",
}
thin = Side(style="thin", color="D0D0D0")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)


def build() -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Gantt"

    cols = ["#", "Phase", "Feature", "Area", "Branch / PR", "Migration", "Status", "Start", "End", "Days", "Notes"]
    widths = [4, 15, 44, 11, 16, 9, 21, 11, 11, 6, 34]
    first_day = D("2026-11-23")  # a Monday
    last_day = max(D(f[7]) for f in FEATURES) + timedelta(days=3)
    ndays = (last_day - first_day).days + 1
    g0 = len(cols) + 1  # first gantt column

    ws["A1"] = "CA Document Manager v2 - feature Gantt chart"
    ws["A1"].font = Font(name=FONT, size=14, bold=True)
    ws["A2"] = ("Edit Status / Start / End (or the FEATURES list in build_gantt.py, then rerun). "
                "Bars are coloured when built: after changing Status / Start / End in Excel, rerun the script. "
                "Today's column is outlined (in Excel). Planned dates are estimates.")
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color="555555")

    hr = 4  # header row
    for i, (name, w) in enumerate(zip(cols, widths), start=1):
        c = ws.cell(hr, i, name)
        c.font = Font(name=FONT, bold=True, color="FFFFFF")
        c.fill = HEAD_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    for d in range(ndays):
        col = g0 + d
        day = first_day + timedelta(days=d)
        c = ws.cell(hr, col, day)
        c.number_format = "d"
        c.font = Font(name=FONT, bold=True, color="FFFFFF", size=8)
        c.fill = HEAD_FILL
        c.alignment = Alignment(horizontal="center")
        ws.column_dimensions[get_column_letter(col)].width = 3.2
        if day.weekday() == 0 or d == 0:  # month/week label above Mondays
            m = ws.cell(hr - 1, col, day)
            m.number_format = "mmm d"
            m.font = Font(name=FONT, size=8, bold=True)

    status_dv = DataValidation(type="list", formula1='"' + ",".join(STATUSES) + '"', allow_blank=False)
    ws.add_data_validation(status_dv)

    r = hr + 1
    for n, (phase, feat, area, br, mig, status, start, end, notes) in enumerate(FEATURES, start=1):
        vals = [n, phase, feat, area, br, mig, status, D(start), D(end), (D(end) - D(start)).days + 1, notes]
        for i, v in enumerate(vals, start=1):
            c = ws.cell(r, i, v)
            c.font = Font(name=FONT, size=9, color="0000FF" if i in (7, 8, 9) else "000000")
            c.border = BORDER
            c.alignment = Alignment(vertical="center", wrap_text=i in (3, 11))
        ws.cell(r, 8).number_format = "yyyy-mm-dd"
        ws.cell(r, 9).number_format = "yyyy-mm-dd"
        status_dv.add(ws.cell(r, 7))
        for d in range(ndays):
            c = ws.cell(r, g0 + d)
            c.border = BORDER
            day = first_day + timedelta(days=d)
            if D(start) <= day <= D(end):  # real fill: shows in every viewer, not only Excel
                c.fill = PatternFill("solid", fgColor=STATUS_COLORS[status])
            elif day.weekday() >= 5:
                c.fill = PatternFill("solid", fgColor="F2F2F2")
        ws.cell(r, 7).font = Font(name=FONT, size=9, bold=True, color=STATUS_COLORS[status])
        r += 1
    last = r - 1

    g_first, g_last = get_column_letter(g0), get_column_letter(g0 + ndays - 1)
    grid = f"{g_first}{hr + 1}:{g_last}{last}"
    for status, color in STATUS_COLORS.items():
        ws.conditional_formatting.add(grid, FormulaRule(
            formula=[f'AND({g_first}${hr}>=$H{hr + 1},{g_first}${hr}<=$I{hr + 1},$G{hr + 1}="{status}")'],
            fill=PatternFill("solid", fgColor=color, bgColor=color), stopIfTrue=True))
    today_side = Side(style="medium", color="D32F2F")
    ws.conditional_formatting.add(f"{g_first}{hr}:{g_last}{last}", FormulaRule(
        formula=[f"{g_first}${hr}=TODAY()"], border=Border(left=today_side, right=today_side)))
    for status, color in STATUS_COLORS.items():  # status cell tint
        ws.conditional_formatting.add(f"G{hr + 1}:G{last}", FormulaRule(
            formula=[f'$G{hr + 1}="{status}"'], font=Font(color=color, bold=True)))

    ws.freeze_panes = ws.cell(hr + 1, 4)
    ws.auto_filter.ref = f"A{hr}:K{last}"
    ws.cell(hr, 10).comment = Comment("Calendar days, End - Start + 1", "gantt")

    # Legend + summary
    lg = wb.create_sheet("Legend")
    lg["A1"] = "Status"
    lg["B1"] = "Meaning"
    lg["C1"] = "Features"
    meaning = {
        "Live": "Merged to main and deployed",
        "Merged (release/next2)": "Built, reviewed, on the release branch; PR to main pending",
        "Built, switched off": "On the release branch, off until its switch-on step",
        "In progress": "Being built now",
        "Waiting on user": "Needs the user (login, decision)",
        "Planned": "Not built yet; dates are estimates",
        "Blocked": "Waiting on someone outside the team",
    }
    for i, s in enumerate(STATUSES, start=2):
        lg.cell(i, 1, s).fill = PatternFill("solid", fgColor=STATUS_COLORS[s])
        lg.cell(i, 1).font = Font(name=FONT, color="FFFFFF", bold=True)
        lg.cell(i, 2, meaning[s]).font = Font(name=FONT)
        lg.cell(i, 3, sum(1 for f in FEATURES if f[5] == s)).font = Font(name=FONT)
    tot = len(STATUSES) + 2
    lg.cell(tot, 1, "Total").font = Font(name=FONT, bold=True)
    lg.cell(tot, 3, len(FEATURES)).font = Font(name=FONT, bold=True)
    for c in ("A1", "B1", "C1"):
        lg[c].font = Font(name=FONT, bold=True, color="FFFFFF")
        lg[c].fill = HEAD_FILL
    lg.column_dimensions["A"].width = 24
    lg.column_dimensions["B"].width = 58
    lg.column_dimensions["C"].width = 10
    lg.cell(tot + 2, 1, "Source: git history (branch first commit to merge) and docs/TODO.md; "
            "planned rows are estimates.").font = Font(name=FONT, size=9, italic=True)

    wb.save(OUT)
    print(OUT)


if __name__ == "__main__":
    build()
