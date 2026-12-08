// Builds the three CA process / roadmap Word documents.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, WidthType,
  ShadingType, AlignmentType, PageOrientation, BorderStyle, VerticalAlign,
  LevelFormat, PageBreak, Footer, PageNumber, TableLayoutType, HeightRule,
} = require("docx");

const OUT = process.argv[2];
const FONT = "Calibri";
const C = {
  navy: "1F3A5F", ink: "222222", muted: "5F6B7A", line: "C9D2DC",
  auto: "D9F2E3", autoInk: "222222",
  help: "DCE9F7", helpInk: "222222",
  manual: "EEEEEE", manualInk: "222222",
  pain: "F6DCD6", painInk: "222222",
  app: "1F3A5F",
  lane: "F4F6F9",
};

// Landscape US Letter, 0.6" margins -> content width 9.8" = 14112 dxa
const PAGE = {
  size: { width: 12240, height: 15840, orientation: PageOrientation.LANDSCAPE },
  margin: { top: 864, bottom: 864, left: 864, right: 864 },
};
const W = 15840 - 864 * 2;

const t = (text, o = {}) => new TextRun({ text, font: FONT, ...o });
const p = (runs, o = {}) => new Paragraph({ children: Array.isArray(runs) ? runs : [t(runs)], spacing: { after: 140, line: 276 }, ...o });
const h1 = (text) => new Paragraph({ children: [t(text)], style: "Heading1" });
const h2 = (text) => new Paragraph({ children: [t(text)], style: "Heading2" });
const bullet = (runs) => new Paragraph({ children: Array.isArray(runs) ? runs : [t(runs)], numbering: { reference: "bul", level: 0 }, spacing: { after: 80 } });
const pageBreak = () => new Paragraph({ children: [new PageBreak()] });
const lead = (text) => p([t(text, { size: 28, color: C.muted })], { spacing: { after: 240 } });

const noBorder = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
const thin = { style: BorderStyle.SINGLE, size: 4, color: C.line };
const borders = (b) => ({ top: b, bottom: b, left: b, right: b });

function cell(content, { width, fill, color = C.ink, bold = false, size = 20, align = AlignmentType.LEFT, border = thin, span = 1, vAlign = VerticalAlign.CENTER, margins } = {}) {
  const paras = (Array.isArray(content) ? content : [content]).map((c) =>
    c instanceof Paragraph ? c : new Paragraph({ alignment: align, spacing: { after: 40 }, children: [t(String(c), { color, bold, size })] }));
  return new TableCell({
    children: paras, width: { size: width, type: WidthType.DXA }, columnSpan: span,
    shading: fill ? { type: ShadingType.CLEAR, color: "auto", fill } : undefined,
    borders: borders(border), verticalAlign: vAlign,
    margins: margins || { top: 80, bottom: 80, left: 110, right: 110 },
  });
}

function table(widths, rows, { header = true, headerFill = C.navy } = {}) {
  return new Table({
    width: { size: widths.reduce((a, b) => a + b, 0), type: WidthType.DXA },
    columnWidths: widths, layout: TableLayoutType.FIXED,
    rows: rows.map((r, i) => new TableRow({
      tableHeader: header && i === 0,
      cantSplit: true,
      children: r.map((v, j) => {
        if (v && v.__cell) return v.make(widths[j]);
        const isHead = header && i === 0;
        return cell(v ?? "", { width: widths[j], fill: isHead ? headerFill : (i % 2 === 0 ? "F8FAFC" : undefined), color: isHead ? "FFFFFF" : C.ink, bold: isHead, size: isHead ? 20 : 20 });
      }),
    })),
  });
}
// styled cell factory for table()
const sc = (text, opts) => ({ __cell: true, make: (width) => cell(text, { width, ...opts }) });

// ---------- Flow diagram: swimlanes x stages ----------
const KIND = {
  pain: { fill: C.pain, color: C.painInk },
  manual: { fill: C.manual, color: C.manualInk },
  help: { fill: C.help, color: C.helpInk },
  auto: { fill: C.auto, color: C.autoInk },
  app: { fill: C.app, color: "FFFFFF" },
  plain: { fill: "FFFFFF", color: C.ink },
};
function stepParas(steps) {
  // steps: [{n, text, kind}] ; returns paragraphs
  return steps.map((s) => new Paragraph({
    spacing: { after: 60 },
    children: [
      ...(s.n ? [t(`${s.n}  `, { bold: true, size: 20, color: KIND[s.kind].color })] : []),
      t(s.text, { size: 18, color: KIND[s.kind].color, bold: s.kind === "app" }),
    ],
  }));
}
function flow(stages, lanes) {
  const laneW = 1700;
  const arrowW = 260;
  const stageW = Math.floor((W - laneW - arrowW * (stages.length - 1)) / stages.length);
  const widths = [laneW];
  stages.forEach((_, i) => { widths.push(stageW); if (i < stages.length - 1) widths.push(arrowW); });
  const total = widths.reduce((a, b) => a + b, 0);
  const gap = { style: BorderStyle.SINGLE, size: 12, color: "FFFFFF" };

  const head = new TableRow({
    cantSplit: true,
    children: [cell("", { width: laneW, border: borders(gap) })].concat(
      stages.flatMap((s, i) => {
        const c = [cell([new Paragraph({ alignment: AlignmentType.CENTER, children: [t(`${s.title}`, { bold: true, color: "FFFFFF", size: 20 })] })], { width: stageW, fill: C.navy, border: borders(gap) })];
        if (i < stages.length - 1) c.push(cell([new Paragraph({ alignment: AlignmentType.CENTER, children: [t("▶", { color: C.navy, size: 22 })] })], { width: arrowW, border: borders(gap), margins: { top: 40, bottom: 40, left: 0, right: 0 } }));
        return c;
      })),
  });
  const rows = lanes.map((lane) => new TableRow({
    cantSplit: true,
    height: { value: 900, rule: HeightRule.ATLEAST },
    children: [cell([new Paragraph({ children: [t(lane.name, { bold: true, size: 20, color: lane.app ? "FFFFFF" : C.navy })] })], { width: laneW, fill: lane.app ? C.app : C.lane, border: borders(gap) })].concat(
      stages.flatMap((_, i) => {
        const steps = lane.cells[i] || [];
        const kind = steps.length ? steps[0].kind : null;
        const c = [cell(steps.length ? stepParas(steps) : [new Paragraph({ children: [] })], {
          width: stageW, fill: kind ? KIND[kind].fill : "FFFFFF", border: borders(gap), vAlign: VerticalAlign.TOP,
        })];
        if (i < stages.length - 1) c.push(cell([new Paragraph({ children: [] })], { width: arrowW, border: borders(gap) }));
        return c;
      })),
  }));
  return new Table({ borders: { top: noBorder, bottom: noBorder, left: noBorder, right: noBorder, insideHorizontal: noBorder, insideVertical: noBorder }, width: { size: total, type: WidthType.DXA }, columnWidths: widths, layout: TableLayoutType.FIXED, rows: [head, ...rows] });
}
function legend(items) {
  const w = Math.floor(W / items.length);
  const widths = items.map(() => w);
  return new Table({ borders: { top: noBorder, bottom: noBorder, left: noBorder, right: noBorder, insideHorizontal: noBorder, insideVertical: noBorder }, 
    width: { size: w * items.length, type: WidthType.DXA }, columnWidths: widths, layout: TableLayoutType.FIXED,
    rows: [new TableRow({ children: items.map(([kind, label]) => cell([new Paragraph({ alignment: AlignmentType.CENTER, children: [t(label, { size: 18, bold: true, color: KIND[kind].color })] })], { width: w, fill: KIND[kind].fill, border: borders({ style: BorderStyle.SINGLE, size: 12, color: "FFFFFF" }) })) })],
  });
}

// ---------- Big number tiles ----------
function tiles(items) {
  const w = Math.floor(W / items.length);
  const gap = { style: BorderStyle.SINGLE, size: 24, color: "FFFFFF" };
  return new Table({ borders: { top: noBorder, bottom: noBorder, left: noBorder, right: noBorder, insideHorizontal: noBorder, insideVertical: noBorder }, 
    width: { size: w * items.length, type: WidthType.DXA }, columnWidths: items.map(() => w), layout: TableLayoutType.FIXED,
    rows: [new TableRow({ children: items.map(([big, small, fill]) => cell([
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 }, children: [t(big, { size: 52, bold: true, color: C.navy })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, children: [t(small, { size: 20, color: C.muted })] }),
    ], { width: w, fill: fill || "EEF3F8", border: borders(gap), margins: { top: 200, bottom: 200, left: 120, right: 120 } })) })],
  });
}

function doc(title, subtitle, body) {
  return new Document({
    creator: "NYA", title,
    styles: {
      default: { document: { run: { font: FONT, size: 22, color: C.ink } } },
      paragraphStyles: [
        { id: "Title", name: "Title", basedOn: "Normal", run: { font: FONT, size: 64, bold: true, color: C.navy }, paragraph: { spacing: { before: 0, after: 200 }, keepNext: true } },
        { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 30, bold: true, color: C.navy }, paragraph: { spacing: { before: 120, after: 120 }, keepNext: true, outlineLevel: 0 } },
        { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 26, bold: true, color: C.navy }, paragraph: { spacing: { before: 160, after: 100 }, keepNext: true, outlineLevel: 1 } },
      ],
    },
    numbering: { config: [{ reference: "bul", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 400, hanging: 260 } } } }] }] },
    sections: [{
      properties: { page: PAGE },
      footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [t(`${title}   |   `, { size: 16, color: C.muted }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: C.muted })] })] }) },
      children: [
        new Paragraph({ spacing: { before: 0, after: 80 }, children: [t(title, { size: 44, bold: true, color: C.navy })] }),
        p([t(subtitle, { size: 24, color: C.muted })], { spacing: { after: 60 } }),
        new Paragraph({ spacing: { after: 280 }, border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: C.line, space: 6 } }, children: [t("NYA, CA Document Manager. December 7, 2026.", { size: 20, color: C.muted })] }),
        ...body,
      ],
    }],
  });
}

// =====================================================================
// Life-cycle matrix: columns = states of one document, rows = aspects
// =====================================================================
function lifecycle(states, rows, loopNote) {
  const labelW = 1500, arrowW = 200;
  const n = states.length;
  const stW = Math.floor((W - labelW - arrowW * (n - 1)) / n);
  const widths = [labelW];
  states.forEach((_, i) => { widths.push(stW); if (i < n - 1) widths.push(arrowW); });
  const total = widths.reduce((a, b) => a + b, 0);
  const gap = borders({ style: BorderStyle.SINGLE, size: 12, color: "FFFFFF" });
  const empty = () => new Paragraph({ children: [] });

  const head = new TableRow({
    cantSplit: true,
    children: [cell([empty()], { width: labelW, border: gap })].concat(states.flatMap((s, i) => {
      const c = [cell([
        new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 20 }, children: [t(String(i + 1), { bold: true, color: "FFFFFF", size: 26 })] }),
        new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 }, children: [t(s, { bold: true, color: "FFFFFF", size: 18 })] }),
      ], { width: stW, fill: C.navy, border: gap })];
      if (i < n - 1) c.push(cell([new Paragraph({ alignment: AlignmentType.CENTER, children: [t("→", { color: C.muted, size: 20 })] })], { width: arrowW, border: gap, margins: { top: 40, bottom: 40, left: 0, right: 0 } }));
      return c;
    })),
  });
  const body = rows.map((r) => new TableRow({
    cantSplit: true,
    children: [cell([new Paragraph({ children: [t(r.label, { bold: true, size: 18, color: C.ink })] })], { width: labelW, fill: r.labelFill || C.lane, border: gap })].concat(
      r.cells.flatMap((v, i) => {
        const kind = r.kinds ? r.kinds[i] : (r.kind || "plain");
        const items = Array.isArray(v) ? v : [v];
        const c = [cell(items.map((x) => new Paragraph({ spacing: { after: 40 }, children: [t(x, { size: 17, color: KIND[kind].color })] })), {
          width: stW, fill: v ? KIND[kind].fill : "FFFFFF", border: gap, vAlign: VerticalAlign.TOP, margins: { top: 70, bottom: 70, left: 90, right: 90 },
        })];
        if (i < n - 1) c.push(cell([empty()], { width: arrowW, border: gap }));
        return c;
      })),
  }));
  const rowsOut = [head, ...body];
  if (loopNote) {
    rowsOut.push(new TableRow({ children: [
      cell([empty()], { width: labelW, border: gap }),
      cell([new Paragraph({ alignment: AlignmentType.CENTER, children: [t(loopNote, { size: 18, color: C.ink })] })], { width: total - labelW, span: widths.length - 1, fill: "F4F6F9", border: gap }),
    ] }));
  }
  return new Table({ borders: { top: noBorder, bottom: noBorder, left: noBorder, right: noBorder, insideHorizontal: noBorder, insideVertical: noBorder }, width: { size: total, type: WidthType.DXA }, columnWidths: widths, layout: TableLayoutType.FIXED, rows: rowsOut });
}
const spacer = (after = 120) => new Paragraph({ spacing: { after }, children: [] });

// ---------------------------------------------------------------------
// Life-cycle content
// ---------------------------------------------------------------------
const RFI_STATES = ["Raised", "Sent to NYA", "Received & logged", "Assigned", "Being answered", "Answered", "Closed or reopened"];
const SUB_STATES = ["Prepared", "Sent to NYA", "Received & logged", "Assigned", "Under review", "Action returned", "Closed or resubmitted"];

const rfiToday = [
  { label: "Who", cells: ["Contractor", "Architect / owner's CA team", "NYA admin (or PM)", "NYA PM", "NYA engineer", "NYA PM, admin", "Architect; contractor may reopen"] },
  { label: "What happens", cells: [
    "Contractor writes the question in ACC, Procore or an email / PDF",
    "Architect checks it, sets the due date, adds NYA as reviewer; NYA gets an email",
    "Admin downloads the question and files, makes a folder on the project drive, types the RFI into the Excel log and picks its phase",
    "PM sets priority and an engineer, usually in a meeting",
    "Engineer works it: calcs, sketch (SSK), marked drawings; writes the answer in the Excel log; drafts pass on Teams",
    "PM checks the answer in the Excel log; it is then copied into ACC (text + PDF) and the answered date typed in",
    "Architect closes it. If the contractor reopens it, it comes back to NYA (step 3)",
  ] },
  { label: "Tools", cells: ["Platform", "Platform, email", "Website, file explorer, Excel", "Excel, meetings", "Calcs, Bluebeam, Excel, Teams", "Excel, ACC website", "Excel, Teams"] },
  { label: "Pain", kind: "pain", cells: [
    "",
    "Easy to miss among other email",
    "Re-typing what the platform knows; 5-10 min per RFI; folder names vary",
    "The log is stale by meeting time",
    "No one place shows who is working on what",
    "The answer is typed twice, in Excel and in ACC; dates typed by hand",
    "Reopened RFIs and late answers slip; status in three places",
  ] },
];

const subToday = [
  { label: "Who", cells: ["Contractor, sub-trades", "Architect / owner's CA team", "NYA admin (or PM)", "NYA PM", "NYA engineer", "NYA PM, admin", "Architect; contractor resubmits"] },
  { label: "What happens", cells: [
    "Contractor builds a package (shop drawings, product data) for a spec section; revision 0",
    "Architect routes it to NYA with a due date (often longer than an RFI's)",
    "Admin downloads the package, files it by spec section and number, logs it in the submittal log",
    "PM assigns a reviewer and priority",
    "Engineer reviews and marks up the package",
    "PM checks the action in the Excel log; the marked package and action (A, B, C, D, E or FIO) are then copied into ACC",
    "A or B: closed. C or D: the contractor sends a new revision, which starts again at step 1",
  ] },
  { label: "Tools", cells: ["Platform", "Platform, email", "Website, file explorer, Excel", "Excel, meetings", "Bluebeam", "Excel, ACC website", "Excel"] },
  { label: "Pain", kind: "pain", cells: [
    "",
    "Due date tracked by hand",
    "Big files; one folder per revision; re-typing",
    "Log stale by meeting time",
    "Markups and status scattered",
    "Action typed twice, in Excel and in ACC",
    "Hard to see which C actions never came back as A or B; revisions blur together",
  ] },
];

// with the app. Built work counts as done (merged to main or not).
const rfiApp = [
  { label: "Done by the app", labelFill: C.auto, kind: "auto", cells: [
    "",
    "RFI appears within 10 min (working hours) once NYA is assignee or co-reviewer; Received by NYA date from ACC history",
    "Placed in the right phase views; only doubtful ones marked Needs review; files and real file names kept; one-click download",
    "NYA's own columns, set per project (for example engineer, priority, notes), edited live by several people; firm people list",
    "Item panel with question, files, responses, history and comments; engineer tally on the dashboard",
    "Responded by NYA date read from ACC once the answer is in ACC; response dashboard",
    "With NYA now / Open with others / Closed groups; reopened RFIs return; overdue shown; admin portal and sync history",
  ] },
  { label: "Next frontier", labelFill: C.help, kind: "help", cells: [
    "Procore as a source",
    "Notice to the assigned engineer",
    "Import each Excel log, then stop using it",
    "Priority lists that re-rank as items close",
    "A list per engineer; links to SSKs and sheets",
    "Write and check the answer in the app, then send it to ACC",
    "One row per round for reopened RFIs",
  ] },
  { label: "Further out", labelFill: C.manual, kind: "manual", cells: [
    "Email / PDF and Excel-only projects",
    "",
    "Automatic filing to the project drive",
    "",
    "Drafts kept in the app instead of Teams; links to Revit revisions",
    "Answer to Procore from the app",
    "Firm-wide reports across projects",
  ] },
  { label: "Limits of what is built", labelFill: C.pain, kind: "pain", cells: [
    "Drafts and RFIs private to others are not visible to NYA's ACC account",
    "Between 20:00 and 06:00, syncs only on Sync now or when the project is opened",
    "Matching by the Increment field handles up to 6 phases; fields removed from ACC can show as \"Unnamed field N\"",
    "Notes older than the app stay in Excel until the import",
    "",
    "Answer still written and checked in Excel, then copied into ACC",
    "Rounds of a reopened RFI share one row",
  ] },
];

const subApp = [
  { label: "Done by the app", labelFill: C.auto, kind: "auto", cells: [
    "",
    "Submittal appears once NYA has any role in a revision; due date = received + 21 business days (set per project)",
    "Submittal view in the same phases as RFIs; one row per revision; files kept",
    "NYA columns per revision; empty fields can be copied from the last revision",
    "Item panel with package, revisions, files and history",
    "Action and returned date read from ACC",
    "Each revision has its own row; earlier revisions stay listed",
  ] },
  { label: "Next frontier", labelFill: C.help, kind: "help", cells: [
    "Procore submittals",
    "Notice to the reviewer",
    "Import the submittal log",
    "Priority lists",
    "Markups linked from Bluebeam",
    "Send the action from the app",
    "Report of C or D actions not yet followed by A or B",
  ] },
  { label: "Further out", labelFill: C.manual, kind: "manual", cells: [
    "Email submittals",
    "",
    "Automatic filing by spec section",
    "",
    "",
    "",
    "Drawing submittal log (ACD / NMA)",
  ] },
  { label: "Limits of what is built", labelFill: C.pain, kind: "pain", cells: [
    "",
    "Until NYA's company and role are set, only submittals naming NYA's own account are listed",
    "On for UCSF; each view's columns still to be chosen",
    "",
    "",
    "Business days are Monday to Friday; holidays are not counted",
    "Reopening the same revision number shows in the panel, not as a new row",
  ] },
];

// =====================================================================
// 1. The life of an RFI and a submittal today
// =====================================================================
const note = (text) => p([t(text, { size: 20, color: C.muted })], { spacing: { before: 120, after: 120 } });

const todayDoc = doc("The life of an RFI and a submittal", "How a CA document moves through NYA today, before CA Document Manager", [
  h1("Purpose"),
  p("During construction the contractor asks questions (RFIs) and sends packages for review (submittals). NYA answers the ones that affect the structure, by the due date, and keeps a record of each answer."),
  p("This document follows one RFI and one submittal from the moment the contractor raises it to the moment it is closed, as NYA handles them today on any CA project. The platform (ACC, Procore, email), the project phases (UCSF calls them increments) and the log columns vary from project to project; the life cycle does not."),
  h2("Life of an RFI"),
  p("An RFI is answered with text, a sketch (SSK) or marked drawings. The contractor can reopen it, which sends it back to NYA."),
  lifecycle(RFI_STATES, rfiToday, "Reopened by the contractor: back to step 3."),
  pageBreak(),
  h2("Life of a submittal"),
  p("A submittal is returned with an action: A reviewed, B furnish as corrected, C revise and resubmit, D rejected, E received, FIO for information. A C or D brings the package back as a new revision."),
  lifecycle(SUB_STATES, subToday, "C or D: the contractor sends revision n+1, which starts again at step 1."),
  pageBreak(),
  h2("Admin work around the life cycle"),
  p("Handling one new RFI (download, file, log, assign) takes 5 to 10 minutes. UCSF receives about 65 RFIs a week, so steps 3 and 4 alone take 5.4 to 10.8 hours a week."),
  table([6000, 3200, 4912], [
    ["Task", "Time today", "Life-cycle state"],
    ["Download, file and log each new RFI or submittal; assign it", "5-10 min per RFI", "3 Received & logged, 4 Assigned"],
    ["Send the RFI and submittal summary to the phase Teams chats", "5 min, twice a week", "7 Closed (reporting)"],
    ["Keep the Bluebeam Studio session current", "about 1 hr a day", "5 Being answered"],
    ["Liaison with the architect's CA admins", "2 hr a day or more", "2 and 6"],
    ["Drawing submittal log (ACDs / NMAs), latest drawings and specs per phase", "about 3 hr a week", "Outside the RFI / submittal life cycle"],
  ]),
  note("The status of a document is kept in three places: the Excel log, Teams messages and the platform. Each project keeps its own log in its own format, which makes firm-wide figures, such as late answers or workload per engineer, hard to produce."),
]);

// =====================================================================
// 2. With the app
// =====================================================================
const savings = [
  ["Task", "State", "Before the app", "With the app", "Saved per week, UCSF (65 RFIs / week)", "Saved per week, smaller project (10 RFIs / week)"],
  ["Download, file, log and assign each new RFI", "3-4", "5-10 min per RFI", "1-2 min per RFI", "6.5 hr (3.8 to 9.2)", "1.0 hr (0.6 to 1.4)"],
  ["Update the log after each answer", "6", "20 min a day", "5 min a day", "1.3 hr", "1.3 hr"],
  ["Teams messages about who has what", "4-5", "25 min a week", "10 min a week", "0.3 hr", "0.3 hr"],
  ["Prepare the priority list for meetings", "4", "30 min a week", "10 min a week", "0.3 hr", "0.3 hr"],
  ["Weekly check of overdue and reopened items", "7", "30 min a week", "5 min a week", "0.4 hr", "0.4 hr"],
  ["Summary to the Teams chats", "7", "10 min a week", "2 min a week", "0.1 hr", "0.1 hr"],
  [sc("Total", { bold: true }), "", sc("11.4 hr a week", { bold: true }), sc("2.5 hr a week", { bold: true }), sc("8.9 hr (6.2 to 11.6)", { bold: true }), sc("3.4 hr (3.0 to 3.8)", { bold: true })],
];

const appDoc = doc("The life cycle with CA Document Manager", "What the app does at each state of an RFI and a submittal, what it does not do yet, and the time it saves", [
  h1("Summary"),
  p("CA Document Manager reads RFIs and submittals from ACC every 10 minutes during working hours, sorts them into the project's views and keeps their dates, files and history. The NYA log columns (engineer, priority, notes) live in the app and several people can edit them at once. The steps it removes are the copying steps: downloading, filing, re-typing into the Excel log, and updating that log after each answer. Writing, checking and copying the answer into ACC is still done as before."),
  p("On UCSF, with about 65 RFIs a week, we estimate a saving of about 9 hours a week (6 to 12, depending on whether an RFI took 5 or 10 minutes to handle before). A project with 10 RFIs a week would save about 3.4 hours. The minutes with the app are an estimate and should be checked by timing one week."),
  p("Nothing in the app is specific to UCSF. Each project defines its own phases, views, columns and people."),
  h2("How to read the next two pages"),
  p("Each column is one state in the life of a document. The rows show what the app does at that state, what is next to build, what is further out and still done by people, and the known limits of what has been built."),
  pageBreak(),
  h2("RFI life cycle with the app"),
  lifecycle(RFI_STATES, rfiApp, "Reopened: the RFI moves back to With NYA now on its own, and the answered date is updated from ACC."),
  spacer(),
  legend([["auto", "Done by the app"], ["help", "Next to build"], ["manual", "Further out; done by people"], ["pain", "Limit of what is built"]]),
  pageBreak(),
  h2("Submittal life cycle with the app"),
  lifecycle(SUB_STATES, subApp, "Revision n+1 arrives as a new row; NYA's notes can be copied from the previous revision."),
  spacer(),
  legend([["auto", "Done by the app"], ["help", "Next to build"], ["manual", "Further out; done by people"], ["pain", "Limit of what is built"]]),
  pageBreak(),
  h2("Time saved"),
  p("Five working days a week. The first row scales with the number of RFIs; ranges use 5 and 10 minutes per RFI before the app."),
  table([3300, 900, 2100, 2100, 2900, 2812], savings),
  note("Not included, and unchanged for now: writing the answer in Excel and copying it into ACC (state 6), Bluebeam Studio upkeep (state 5), liaison with the architect, and CCD and NMA / ACD packages, together about 3 hours a day on UCSF. Saving files to the project drive (state 3) is still a manual step."),
]);

// =====================================================================
// 3. Roadmap
// =====================================================================
const cov = (text, kind) => sc(text, { fill: KIND[kind].fill, color: KIND[kind].color, size: 18, vAlign: VerticalAlign.TOP });
const coverage = [
  ["Life-cycle state", "November 23", "December 7", "Next"],
  [sc("1  Raised", { bold: true }), cov("Outside NYA", "manual"), cov("Outside NYA", "manual"), cov("Procore as a source", "help")],
  [sc("2  Sent to NYA", { bold: true }), cov("One-project web app: search ACC RFIs, table, Excel export", "help"), cov("RFIs and submittals, any project, every 10 min; Received by NYA date", "auto"), cov("Notices to engineers", "help")],
  [sc("3  Received & logged", { bold: true }), cov("Exported or re-typed into the Excel log", "pain"), cov("Sorted into phase views; files kept; NYA log columns in the app", "auto"), cov("Excel log import; save to the project drive", "help")],
  [sc("4  Assigned", { bold: true }), cov("Excel and meetings", "pain"), cov("NYA's own columns (e.g. engineer, notes), edited live; firm people list", "auto"), cov("Priority lists", "help")],
  [sc("5  Being answered", { bold: true }), cov("Teams and Bluebeam", "pain"), cov("Item panel; engineer tally", "help"), cov("A list per engineer; links to SSKs", "help")],
  [sc("6  Answered", { bold: true }), cov("Written and checked in Excel, copied into ACC", "pain"), cov("Still written in Excel and copied into ACC; answered date and dashboard from ACC", "help"), cov("Write, check and send the answer from the app", "help")],
  [sc("7  Closed / reopened", { bold: true }), cov("Chased by hand", "pain"), cov("Open and Closed groups; reopened items return; admin portal", "auto"), cov("One row per round; C-not-B report", "help")],
];

const twoWeeks = [
  ["Date", "Work completed", "States affected"],
  ["Nov 25", "Version 2 core: database, Microsoft sign-in, ACC sync every 10 minutes, phase sorting with Needs review, shared Accept / Reject, files and history, Received by NYA date, row flags, INC 3 log export", "2, 3, 4, 7"],
  ["Nov 30", "Several projects: setup page, roles, ACC connection per project", "All"],
  ["Dec 1", "Custom field names from ACC history; highlight rules editor; views defined by rules", "3"],
  ["Dec 2", "Version 2 live on Azure; closed RFIs listed; With NYA now / Open with others / Closed groups", "7"],
  ["Dec 3", "Fewer false Needs review results in phase matching; accessibility, error handling and speed fixes", "3"],
  ["Dec 4", "Received by NYA as a default column; Responded by NYA column; separate test database; releases from main", "2, 6"],
  ["Dec 5", "NYA log columns, admin portal, monitoring, response dashboard", "3-7"],
  ["Dec 6", "Submittals (one row per revision, due in 21 business days), cell editing lock with live updates, firm people directory, engineer tally", "Submittals; 4"],
  ["Dec 7", "All built work live on the site (eight packages). Submittals checked against live ACC data (2,969 items read, none twice), kept switched off until each view's columns are chosen. Excel export follows the highlight filter; the RFIs-not-in-any-view check prepared ahead. Co-reviewer RFIs NYA already answered move to Open, with others. Submittals switched on for UCSF and fully synced (2,970 items)", "All; 4-6; submittals"],
];

const next = [
  ["When", "Step", "States affected", "Needs"],
  ["This week", "Finish the submittal switch-on: NYA's company and role, the submittal log export, each view's columns", "Submittals", "NYA's company / role in setup and the base columns, from the PM"],
  ["This week", "Answers made through NYA's earlier ACC accounts count as NYA's", "6", "The names of those accounts"],
  ["This week", "Load the people list from Microsoft Entra", "4", "Directory access from IT"],
  ["Next 2-4 weeks", "Import the Excel CA log, one log at a time, then stop using it", "3", "Column mapping with the PM"],
  ["Next 2-4 weeks", "Set up a second project that is not UCSF", "All", "A PM and a project to pilot"],
  ["Next 2-4 weeks", "Time one week of admin work with the app", "All", "Time notes from the admin and PM"],
  ["Later", "Procore, email / PDF and Excel logs as sources", "1-2", "A plan per source"],
  ["Later", "Write and check answers in the app and send them to ACC; save files to the project drive automatically", "3, 6", "Write access to ACC"],
  ["Later", "Notices to engineers; one row per round; C-not-B report; ACD / NMA log", "2, 7", "Scope with the PMs"],
];

const roadmapDoc = doc("CA Document Manager roadmap", "Progress from November 23 to December 7, 2026, and the next steps", [
  h1("Where things stand"),
  p("On November 23 the CA log was an Excel file kept by hand. A small web app could search one project's ACC RFIs and export them to Excel, but each RFI was still entered in the log by hand, and each answer was written and checked in the log and then copied into ACC. The work ran from November 25 to December 7. By December 7 the app serves several projects and carries RFIs and submittals from the moment they reach NYA to the moment they close: logging, phase sorting, NYA's own columns, dates and reporting are done in the app. Answers are still written and checked in Excel and copied into ACC."),
  p("The table shows how much of each state the app handles. Everything built is on the live site. Submittals are switched on for UCSF; each view's columns are still to be chosen."),
  table([2600, 3800, 3900, 3812], coverage),
  spacer(),
  legend([["pain", "Done by hand"], ["help", "App assists, or next to build"], ["auto", "Done by the app"], ["manual", "Outside NYA"]]),
  pageBreak(),
  h2("The last two weeks"),
  table([1500, 9000, 3612], twoWeeks),
  pageBreak(),
  h2("Next steps"),
  table([1700, 6000, 2000, 4412], next),
  h2("Known limits of what is built"),
  p("The app reads ACC only, and sees only what NYA's ACC account can see, so drafts and RFIs private to others are not listed. Automatic syncs run from 06:00 to 20:00 Pacific; outside those hours a sync runs when someone opens the project or presses Sync now. Phase matching by the Increment field handles up to six phases. A reopened RFI keeps one row, so its rounds share the NYA columns. Answers are still written in Excel and copied into ACC. NYA columns are set per project, so fields such as priority exist only where a project adds them. Submittals are on for UCSF, but until NYA's company and role are set in setup only submittals naming NYA's own account are listed; business days do not count holidays, and the time savings have not been measured."),
]);

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  for (const [name, d] of [["1 - Life of an RFI and a submittal today.docx", todayDoc], ["2 - The life cycle with the app.docx", appDoc], ["3 - Roadmap.docx", roadmapDoc]]) {
    fs.writeFileSync(path.join(OUT, name), await Packer.toBuffer(d));
    console.log("wrote", name);
  }
})();
