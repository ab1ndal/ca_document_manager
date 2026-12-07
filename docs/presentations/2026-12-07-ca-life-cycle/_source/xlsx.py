import sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation

out = sys.argv[1]
NAVY = "1F3A5F"
head_font = Font(bold=True, color="FFFFFF")
head_fill = PatternFill("solid", fgColor=NAVY)
input_fill = PatternFill("solid", fgColor="FFF6E5")
green = PatternFill("solid", fgColor="D9F2E3")
thin = Side(style="thin", color="C9D2DC")
box = Border(top=thin, bottom=thin, left=thin, right=thin)
wrap = Alignment(wrap_text=True, vertical="top")

wb = Workbook()

# ---------------- Inputs ----------------
ws = wb.active
ws.title = "Inputs"
ws["A1"] = "CA time savings: inputs"
ws["A1"].font = Font(bold=True, size=16, color=NAVY)
ws["A2"] = "Change the yellow cells. Every other sheet recalculates."
ws["A2"].font = Font(italic=True, color="5F6B7A")
inputs = [
    ("RFIs reaching NYA per week", 65, "UCSF: about 65 a week; use about 10 for a smaller project"),
    ("Work days per week", 5, ""),
    ("Weeks per year", 48, "Allowing for holidays and leave"),
    ("Loaded hourly cost ($, optional)", 0, "Leave 0 to show hours only"),
    ("Minutes per RFI before the app: low", 5, "Download, file, log and assign one RFI"),
    ("Minutes per RFI before the app: high", 10, ""),
    ("Minutes per RFI with the app", 1.5, "Estimate: 1-2 min (confirm Needs review, set engineer, save files)"),
]
for i, (label, val, note) in enumerate(inputs, start=4):
    ws.cell(i, 1, label)
    c = ws.cell(i, 2, val)
    c.fill = input_fill
    c.border = box
    ws.cell(i, 3, note).font = Font(color="5F6B7A")
ws.column_dimensions["A"].width = 44
ws.column_dimensions["B"].width = 12
ws.column_dimensions["C"].width = 70
RFIS, DAYS, WEEKS, RATE, LO, HI, APP = ("Inputs!$B$4", "Inputs!$B$5", "Inputs!$B$6", "Inputs!$B$7", "Inputs!$B$8", "Inputs!$B$9", "Inputs!$B$10")

# ---------------- Time savings ----------------
ts = wb.create_sheet("Time savings")
cols = ["Task", "Life-cycle state", "Unit", "Minutes before the app", "Minutes with the app", "Times per week",
        "Today (min / week)", "With app (min / week)", "Saved (min / week)", "Saved (hr / week)", "Status", "Basis"]
widths = [38, 12, 14, 11, 13, 10, 13, 14, 13, 12, 26, 36]
for j, (h, w) in enumerate(zip(cols, widths), start=1):
    c = ts.cell(1, j, h)
    c.font, c.fill, c.alignment, c.border = head_font, head_fill, Alignment(wrap_text=True, vertical="center"), box
    ts.column_dimensions[c.column_letter].width = w
ts.row_dimensions[1].height = 32

tasks = [
    ("Download, file, log and assign each new RFI", "3-4", "per RFI", f"=({LO}+{HI})/2", f"={APP}", None, "Built", "5-10 min per RFI"),
    ("Update the log after each answer", "6", "per day", 20, 5, None, "Built", "Estimate"),
    ("\"Who has what\" messages on Teams", "4-5", "per week", 25, 10, None, "Built", "Estimate"),
    ("Prepare the priority list for meetings", "4", "per week", 30, 10, None, "Built", "Estimate"),
    ("Weekly overdue and reopened check", "7", "per week", 30, 5, None, "Built", "Estimate"),
    ("Summary to the Teams chats", "7", "per week", 10, 2, None, "Built", "Estimate (5 min, twice a week)"),
]
dv_unit = DataValidation(type="list", formula1='"per RFI,per day,per week"', allow_blank=False)
ts.add_data_validation(dv_unit)
first = 2
for i, (task, state, unit, today, app, perph, status, src) in enumerate(tasks, start=first):
    vals = [task, state, unit, today, app, f'=IF(C{i}="per RFI",{RFIS},IF(C{i}="per day",{DAYS},1))']
    for j, v in enumerate(vals, start=1):
        c = ts.cell(i, j, v)
        c.border, c.alignment = box, wrap
    for j in (3, 4, 5):
        if not (i == first and j in (4, 5)):
            ts.cell(i, j).fill = input_fill
    dv_unit.add(ts.cell(i, 3))
    mult = f"F{i}"
    ts.cell(i, 7, f"=D{i}*{mult}")
    ts.cell(i, 8, f"=E{i}*{mult}")
    ts.cell(i, 9, f"=G{i}-H{i}")
    ts.cell(i, 10, f"=ROUND(I{i}/60,1)")
    ts.cell(i, 11, status)
    ts.cell(i, 12, src)
    for j in range(7, 13):
        ts.cell(i, j).border = box
        ts.cell(i, j).alignment = wrap
last = first + len(tasks) - 1
tot = last + 1
ts.cell(tot, 1, "Total").font = Font(bold=True)
for j, col in ((7, "G"), (8, "H"), (9, "I")):
    ts.cell(tot, j, f"=SUM({col}{first}:{col}{last})").font = Font(bold=True)
ts.cell(tot, 10, f"=ROUND(I{tot}/60,1)").font = Font(bold=True, color="1E7B4F")
for j in range(1, 13):
    ts.cell(tot, j).border = box
    ts.cell(tot, j).fill = green

r = tot + 2
summary = [
    ("Hours today per week", f"=ROUND(G{tot}/60,1)"),
    ("Hours with the app per week", f"=ROUND(H{tot}/60,1)"),
    ("Hours saved per week", f"=ROUND(I{tot}/60,1)"),
    ("Hours saved per year", f"=ROUND(I{tot}/60*{WEEKS},0)"),
    ("Cost saved per year ($)", f'=IF({RATE}>0,ROUND(I{tot}/60*{WEEKS}*{RATE},0),"set an hourly cost on Inputs")'),
    ("Share of this admin time saved", f"=IF(G{tot}>0,I{tot}/G{tot},0)"),
    ("Hours saved per week, low (5 min per RFI before)", f"=ROUND((I{tot}-({LO}+{HI})/2*{RFIS}+{LO}*{RFIS})/60,1)"),
    ("Hours saved per week, high (10 min per RFI before)", f"=ROUND((I{tot}-({LO}+{HI})/2*{RFIS}+{HI}*{RFIS})/60,1)"),
]
for k, (label, f) in enumerate(summary):
    ts.cell(r + k, 1, label).font = Font(bold=True)
    c = ts.cell(r + k, 2, f)
    c.font = Font(bold=True, color=NAVY)
ts.cell(r + 5, 2).number_format = "0%"
note = r + len(summary) + 1
ts.cell(note, 1, "Not counted (still people's work): uploading answers, Bluebeam Studio upkeep (~1 hr/day), liaison with the architect (~2 hr/day), CCD and NMA / ACD packages.").font = Font(italic=True, color="5F6B7A")
ts.cell(note + 1, 1, "App times are estimates; confirm them with one timed week.").font = Font(italic=True, color="5F6B7A")
ts.freeze_panes = "B2"

# ---------------- Frontier ----------------
fr = wb.create_sheet("Frontier")
fcols = ["Document", "#", "Life-cycle state", "Done by the app (built)", "Next frontier", "Further out", "Limits of what is built"]
fw = [11, 4, 20, 46, 40, 36, 44]
for j, (h, w) in enumerate(zip(fcols, fw), start=1):
    c = fr.cell(1, j, h)
    c.font, c.fill, c.border = head_font, head_fill, box
    fr.column_dimensions[c.column_letter].width = w
rows = [
    ("RFI", 1, "Raised", "", "Procore as a source", "Email / PDF and Excel-only projects", "Drafts and RFIs private to others are not visible to NYA's ACC account"),
    ("RFI", 2, "Sent to NYA", "Appears within 10 min (working hours) once NYA is assignee or co-reviewer; Received by NYA date", "Notice to the assigned engineer", "", "Between 20:00 and 06:00, syncs only on Sync now or when the project is opened"),
    ("RFI", 3, "Received & logged", "Placed in phase views; only doubtful ones Needs review; files kept; one-click download", "Import each Excel log, then stop using it", "Automatic filing to the project drive", "Increment field matching up to 6 phases; removed ACC fields can show as Unnamed field N"),
    ("RFI", 4, "Assigned", "NYA's own columns set per project (e.g. engineer, priority, notes), edited live; firm people list", "Priority lists that re-rank", "", "Notes older than the app stay in Excel until the import"),
    ("RFI", 5, "Being answered", "Item panel: question, files, responses, history, comments; engineer tally on the dashboard", "A list per engineer; links to SSKs and sheets", "Drafts kept in the app instead of Teams; links to Revit revisions", ""),
    ("RFI", 6, "Answered", "Responded by NYA date read from ACC once the answer is in ACC; response dashboard", "Write and check the answer in the app, then send it to ACC", "Answer to Procore from the app", "Answer still written and checked in Excel, then copied into ACC"),
    ("RFI", 7, "Closed or reopened", "With NYA now / Open with others / Closed; reopened return; overdue; admin portal, sync history", "One row per round", "Firm-wide reports across projects", "Rounds of a reopened RFI share one row"),
    ("Submittal", 1, "Prepared", "", "Procore submittals", "Email submittals", ""),
    ("Submittal", 2, "Sent to NYA", "Appears once NYA has any role in a revision; due = received + 21 business days (per project)", "Notice to the reviewer", "", "20 read-only checks against live ACC data still to run"),
    ("Submittal", 3, "Received & logged", "Submittal view in the same phases; one row per revision; files kept", "Import the submittal log", "Automatic filing by spec section", "Off on the live site until those checks pass"),
    ("Submittal", 4, "Assigned", "NYA columns per revision; copy empty fields from the last revision", "Priority lists", "", ""),
    ("Submittal", 5, "Under review", "Item panel with package, revisions, files, history", "Markups linked from Bluebeam", "", ""),
    ("Submittal", 6, "Action returned", "Action and returned date from ACC", "Send the action from the app", "", "Business days Mon-Fri; holidays not counted"),
    ("Submittal", 7, "Closed or resubmitted", "Each revision its own row; earlier revisions stay listed", "Report: C or D not followed by A or B", "Drawing submittal log (ACD / NMA)", "Reopening the same revision shows in the panel only"),
]
fills = [None, None, None, PatternFill("solid", fgColor="D9F2E3"), PatternFill("solid", fgColor="DCE9F7"), PatternFill("solid", fgColor="EEEEEE"), PatternFill("solid", fgColor="FDE8E4")]
for i, row in enumerate(rows, start=2):
    for j, v in enumerate(row, start=1):
        c = fr.cell(i, j, v)
        c.border, c.alignment = box, wrap
        if fills[j - 1] is not None and v:
            c.fill = fills[j - 1]
fr.freeze_panes = "D2"
fr.auto_filter.ref = f"A1:G{len(rows) + 1}"

# ---------------- Roadmap ----------------
rm = wb.create_sheet("Roadmap")
rcols = ["When", "Step", "Life-cycle states", "Needs", "Status"]
rw = [16, 58, 34, 36, 14]
for j, (h, w) in enumerate(zip(rcols, rw), start=1):
    c = rm.cell(1, j, h)
    c.font, c.fill, c.border = head_font, head_fill, box
    rm.column_dimensions[c.column_letter].width = w
road = [
    ("Nov 25", "Version 2 core: database, Microsoft sign-in, ACC sync every 10 min, phase sorting with Needs review, shared Accept / Reject, files and history, Received by NYA date, row flags, INC 3 log export", "2, 3, 4, 7", "", "Done"),
    ("Nov 30", "Several projects: setup page, roles, ACC connection per project", "All", "", "Done"),
    ("Dec 1", "Field names from history; highlight rules editor; views from rules", "3", "", "Done"),
    ("Dec 2", "Version 2 live on Azure; closed RFIs; With NYA now / Open with others / Closed", "7", "", "Done"),
    ("Dec 3", "Fairer phase matching; quality pass; automated test runs", "3", "", "Done"),
    ("Dec 4", "Received by NYA as a default column; Responded by NYA column; separate test database; releases from main", "2, 6", "", "Done"),
    ("Dec 5", "NYA log columns, admin portal, monitoring, response dashboard", "3-7", "", "Done"),
    ("Dec 6-7", "Submittals (per revision, 21 business days), cell lock + live updates, people directory, engineer tally", "Submittals; 4", "", "Done"),
    ("This week", "Put the remaining built work on the live site, in four packages", "3-7", "One ACC sign-in for the sync check", "Next"),
    ("This week", "Check and switch on submittals", "Submittals 1-7", "ACC sign-in (20 read-only checks)", "Next"),
    ("This week", "People list from Microsoft Entra", "4", "Directory access from IT", "Next"),
    ("Next 2-4 weeks", "Import the Excel CA log, one log at a time, then retire it", "3", "Column mapping with the PM", "Planned"),
    ("Next 2-4 weeks", "Onboard a second, non-UCSF project", "All", "A PM and project to pilot", "Planned"),
    ("Next 2-4 weeks", "Time one week with the app", "All", "Admin and PM time notes", "Planned"),
    ("Later", "Procore, email / PDF and Excel logs as sources", "1-2", "Plan per source", "Later"),
    ("Later", "Write and check answers in the app and send them to ACC; file to the project drive automatically", "3, 6", "Write access to ACC", "Later"),
    ("Later", "Engineer notices; per-round rows; C-not-B report; ACD / NMA log", "2, 7", "Scope with PMs", "Later"),
]
for i, row in enumerate(road, start=2):
    for j, v in enumerate(row, start=1):
        c = rm.cell(i, j, v)
        c.border, c.alignment = box, wrap
rm.freeze_panes = "A2"
rm.auto_filter.ref = f"A1:E{len(road) + 1}"

wb.save(out)
print("wrote", out)
