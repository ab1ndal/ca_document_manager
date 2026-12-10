// Every Excel export, written by the app's xlsx writer (`lib/excel.js`) from fixed rows and read
// back from the file: sheet names, frozen rows, column widths and styles, cell values and types (dates as
// dates), number formats, fonts, fills, borders, alignment, notes, workbook subject. The stored
// snapshot (`__snapshots__/excelOutput.test.js.snap`) was recorded from the exceljs writer; any
// writer change must keep it, or list each difference. `EXCEL_SAMPLES_DIR=<dir>` also saves each
// file there, to open in Excel.
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import process from "node:process";
import { Buffer } from "node:buffer";
import { describe, it, expect } from "vitest";
import * as Excel from "../excel.js";
import { buildViewWorkbook } from "../exportWorkbook.js";
import { buildValuesWorkbook } from "../archivedColumns.js";
import { buildDashboardWorkbook } from "../dashboard.js";
import { buildInc3LogRows, buildInc3LogWorkbook, blankInc3LogColumns, roundsSummary } from "../inc3LogExport.js";
import { SUBMITTAL_LOG_HEADERS, buildSubmittalLog } from "../submittalLogExport.js";

const AT = new Date("2026-12-06T18:00:00Z");

const noteText = (n) => {
  if (n === undefined || n === null) return undefined;
  if (typeof n === "string") return n;
  return (n.texts || []).map((t) => t.text).join("");
};

const plain = (v) => {
  if (v instanceof Date) return { date: v.toISOString() };
  if (v && typeof v === "object" && Array.isArray(v.richText)) return v.richText.map((t) => t.text).join("");
  return v ?? null;
};

const defined = (o) => {
  if (!o || typeof o !== "object") return undefined;
  const out = Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined));
  return Object.keys(out).length ? out : undefined;
};

/** The written file read back: what a person opening it sees. */
async function readBack(wb) {
  const buffer = await wb.xlsx.writeBuffer();
  const dir = process.env.EXCEL_SAMPLES_DIR;
  if (dir) {
    const name = expect.getState().currentTestName.split(">").pop().trim().split(/[:(]/)[0].trim();
    writeFileSync(join(dir, `${name.replace(/[^A-Za-z0-9]+/g, "_")}_${wb.worksheets.length}sheets_${Date.now() % 100000}.xlsx`), Buffer.from(buffer));
  }
  const back = new Excel.Workbook();
  await back.xlsx.load(buffer);
  const sheets = [];
  back.eachSheet((ws) => {
    const view = ws.views?.[0] || {};
    const columns = [];
    for (let i = 1; i <= ws.columnCount; i++) {
      // column styles reach cells added later and empty ones (archived values: Value dates, wrap)
      const col = ws.getColumn(i);
      columns.push(Object.fromEntries(Object.entries({
        width: col.width ?? null, numFmt: col.numFmt || undefined, alignment: defined(col.alignment), font: defined(col.font),
      }).filter(([, v]) => v !== undefined)));
    }
    const rows = [];
    ws.eachRow({ includeEmpty: false }, (row, n) => {
      const cells = [];
      row.eachCell({ includeEmpty: false }, (cell, c) => {
        cells.push(
          Object.fromEntries(
            Object.entries({
              c,
              value: plain(cell.value),
              numFmt: cell.numFmt || undefined,
              font: defined(cell.font),
              fill: cell.fill?.type === "pattern" && cell.fill.pattern !== "none" ? cell.fill : undefined,
              border: defined(cell.border),
              alignment: defined(cell.alignment),
              note: noteText(cell.note),
            }).filter(([, v]) => v !== undefined)
          )
        );
      });
      rows.push({ n, height: row.height ?? null, cells });
    });
    sheets.push({ name: ws.name, frozen: view.state === "frozen" ? view.ySplit : null, columns, rows });
  });
  return { creator: back.creator ?? null, subject: back.subject || null, created: back.created?.toISOString?.() === AT.toISOString() ? AT.toISOString() : "(write time)", sheets };
}

describe("Excel exports, as written", () => {
  it("view export (Included, Needs review, About): labels, dates, highlight fill, header note", async () => {
    const status = { id: "s", key: "nya:s", type: "choice", options: [{ id: "o1", label: "In review" }] };
    const fields = [
      { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 1 },
      { key: "title", label: "Title", type: "string", enabled: true, order: 2 },
      { key: "createdAt", label: "Created", type: "datetime", enabled: true, order: 3 },
      { key: "nya:s", label: "NYA status", type: "nya-choice", enabled: true, order: 4, internal: status },
      { key: "nya:d", label: "Due to PM", type: "nya-date", enabled: true, order: 5, internal: { id: "d", key: "nya:d", type: "date" } },
      { key: "nya:y", label: "Hot", type: "nya-yesno", enabled: true, order: 6, internal: { id: "y", key: "nya:y", type: "yesno" } },
      { key: "nya:n", label: "Notes", type: "nya-notes", enabled: true, order: 7, internal: { id: "n", key: "nya:n", type: "notes" } },
    ];
    const data = {
      flagDefs: [{ key: "hot", label: "Hot item", color: "red", active: true }],
      items: [
        { id: "r1", customIdentifier: "0001", title: "Beam at grid 4", createdAt: "2026-03-01T17:00:00Z", "nya:s": "o1", "nya:d": "2026-03-14", "nya:y": true, "nya:n": "line one\nline two", flags: ["hot"], newState: "new" },
        { id: "r2", customIdentifier: "0002", title: "A much longer title that runs past the sixty character width cap", newState: "updated" },
      ],
      review: [{ id: "r3", customIdentifier: "0003", title: "Doubt", reason: "mismatch" }],
      counts: { included: 2, review: 1 },
      sync: { lastSyncAt: "2026-12-06T17:00:00Z" },
      warnings: ["One warning"],
    };
    const wb = buildViewWorkbook(Excel, data, fields, {}, { view: "INC 3", group: "with_nya" }, AT);
    expect(await readBack(wb)).toMatchSnapshot();
  });

  it("view export of submittal revision rows: the earlier revision's blank column has a header note", async () => {
    const fields = [
      { key: "number", label: "Number", type: "string", enabled: true, order: 1 },
      { key: "statusLabel", label: "Source status", type: "string", enabled: true, order: 2 },
    ];
    const data = {
      items: [
        { id: "s1~1", submittalId: "s1", number: "03 30 00-12", revision: 1, isCurrentRevision: true, statusLabel: "Open" },
        { id: "s1~0", submittalId: "s1", number: "03 30 00-12", revision: 0, isCurrentRevision: false, statusLabel: null, _blank: { statusLabel: "earlier revision" } },
      ],
    };
    const wb = buildViewWorkbook(Excel, data, fields, {}, { view: "All submittals", kind: "submittal" }, AT);
    expect(await readBack(wb)).toMatchSnapshot();
  });

  it("archived column values: date column and notes column", async () => {
    const values = [
      { rfiNumber: "0001", title: "Beam", viewName: "INC 3", value: "2026-03-14", updatedBy: "Ana Zhou", updatedAt: "2026-03-15T18:00:00Z" },
      { rfiNumber: null, title: null, value: null },
    ];
    const date = buildValuesWorkbook(Excel, { type: "date", scope: "view" }, values);
    const notes = buildValuesWorkbook(Excel, { type: "notes", scope: "project" }, [{ rfiNumber: "0002", value: "a\nb", display: "a\nb" }]);
    expect(await readBack(date)).toMatchSnapshot();
    expect(await readBack(notes)).toMatchSnapshot();
  });

  it("dashboard: numbers as numbers, dates as dates, wide title / value columns", async () => {
    const sheets = [
      {
        name: "Summary",
        columns: [{ header: "Measure", key: "label", type: "string" }, { header: "Value", key: "value", type: "string" }],
        rows: [{ label: "Answered", value: "12" }, { label: "Empty", value: null }],
      },
      {
        name: "RFIs",
        columns: [
          { header: "RFI", key: "number", type: "string" },
          { header: "Title", key: "title", type: "string" },
          { header: "Received", key: "received", type: "date" },
          { header: "Days", key: "days", type: "int" },
          { header: "Updated", key: "updated", type: "datetime" },
        ],
        rows: [{ number: "0001", title: "Beam", received: "2026-03-02", days: 4, updated: "2026-03-05T18:00:00Z" }, { number: "0002", days: "x" }],
      },
    ];
    expect(await readBack(buildDashboardWorkbook(Excel, sheets, AT))).toMatchSnapshot();
  });

  it("INC 3 log: master headers, dates, suggested italic + note, rounds bold + notes, blank and team notes", async () => {
    const log = (over = {}) => ({
      "Hot RFIs": "", "RFI Number": "316.1", Description: "INC 3 - Seq 15 - Beam", SEQ: "15", "Trade Partner": "Schuff",
      "RFI Rec'd": "2026-03-02", "Due (+7 days)": "2026-03-09", "Due (ACC)": "2026-03-13", Returned: null, "Days Held": 8,
      Response: "[JB] ACD required.", Engr: "JB", "SSK#": "SSK-316-01", "INFO/NMA/ACD/RFI": "ACD", "CCD #": "", "NMA/ACD #": "NMA 12",
      _suggested: ["INFO/NMA/ACD/RFI"], ...over,
    });
    const items = [
      { inc3Log: log({ "RFI Number": "1392.1", _rounds: 2, _roundsNote: "NYA answered this RFI 2 times." }) },
      { inc3Log: log({ _blank: { "Trade Partner": "no field named Trade Partner" } }), _backWithNya: "2026-03-14T18:00:00Z" },
    ];
    const rows = buildInc3LogRows(items);
    rows[0].notes = new Map([["Engr", "Team: Jo Bloggs (JB); Ana Zhou (AZ)"]]);
    const wb = buildInc3LogWorkbook(Excel, rows, AT, {
      group: "closed",
      blank: blankInc3LogColumns(items),
      rounds: roundsSummary(rows),
      headerNotes: new Map([["Engr", ["From the NYA column Engr."]]]),
    });
    expect(await readBack(wb)).toMatchSnapshot();
  });

  it("INC 3 log of a reopened RFI: one row per review round, older round first", async () => {
    const log = (over = {}) => ({
      "Hot RFIs": "", "RFI Number": "4487.1", Description: "INC 3 - NMA", "RFI Rec'd": "2026-08-24", "Due (+7 days)": "2026-08-31",
      Returned: "2026-08-26", "Days Held": 2, Response: "[AG] NMA required.", Engr: "AG, AM, AZ", "INFO/NMA/ACD/RFI": "NMA", ...over,
    });
    const items = [
      { id: "abc~2", rfiId: "abc", round: 2, roundCount: 2, isCurrentRound: true,
        inc3Log: log({ "RFI Number": "4487.1 (reopened)", "RFI Rec'd": "2026-09-08", "Due (+7 days)": "2026-09-15", Returned: "2026-09-08", "Days Held": 0, Response: "[AG] No NMA required.", Engr: "AG, VK" }) },
      { id: "abc", rfiId: "abc", round: 1, roundCount: 2, isCurrentRound: false, inc3Log: log() },
    ];
    const rows = buildInc3LogRows(items);
    const wb = buildInc3LogWorkbook(Excel, rows, AT, { group: "all", blank: blankInc3LogColumns(items), rounds: roundsSummary(rows) });
    expect(await readBack(wb)).toMatchSnapshot();
  });

  it("Submittals log: OVERDUE, dates, header notes, subject", async () => {
    const layout = {
      id: "inc3-submittals", name: "Submittals log", headers: [...SUBMITTAL_LOG_HEADERS],
      team: ["Addl Notes", "Engr"], overridable: [], mapping: { "Addl Notes": { key: "nya:notes" } }, notInLayout: [],
    };
    const row = (over = {}) => ({
      id: "s1", number: "033100-01", specSection: "033100", revision: 1, priority: "High", title: "Concrete mix design",
      receivedByNyaAt: "2026-11-02T17:00:00Z", respondedByNyaAt: null, daysHeld: 34, nyaDueDate: "2026-11-20",
      nyaReviewDue: "2026-12-01", response: null, "nya:notes": "Check w/c ratio", ...over,
    });
    const rows = [row(), row({ id: "s2", number: "033100-02", respondedByNyaAt: "2026-11-10T18:00:00Z", response: "Approved", nyaDueDate: null })];
    const wb = buildSubmittalLog(rows, layout, {
      Excel, columns: [{ key: "nya:notes", name: "Addl Notes", type: "notes" }], exportedAt: AT, group: "closed", reviewDays: 21,
    });
    expect(await readBack(wb)).toMatchSnapshot();
  });
});
