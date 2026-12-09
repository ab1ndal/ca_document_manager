import { describe, it, expect, vi } from "vitest";
import * as Excel from "../excel.js";
import {
  INC3_DUE_COLUMN,
  INC3_LOG_COLUMNS,
  blankColumnsMessage,
  blankInc3LogColumns,
  buildInc3LogRows,
  buildInc3LogWorkbook,
  exportInc3Log,
  inc3DueHeader,
  roundsHeaderNote,
  roundsSummary,
  roundsToastText,
  toExcelDate,
} from "../inc3LogExport.js";

const log = (over = {}) => ({
  "Hot RFIs": "",
  "RFI Number": "316.1",
  Description: "INC 3 - Seq 15 - Beam",
  SEQ: "15",
  "Trade Partner": "Schuff",
  "RFI Rec'd": "2026-03-02",
  "Due (+7 days)": "2026-03-09",
  "Due (ACC)": "2026-03-13",
  Returned: null,
  "Days Held": 8,
  Response: "[JB] ACD required.",
  Engr: "JB",
  "SSK#": "SSK-316-01",
  "INFO/NMA/ACD/RFI": "ACD",
  "CCD #": "",
  "NMA/ACD #": "NMA 12",
  _suggested: ["INFO/NMA/ACD/RFI"],
  ...over,
});

describe("INC 3 log export", () => {
  it("columns match the master sheet exactly", () => {
    expect(INC3_LOG_COLUMNS).toEqual([
      "Hot RFIs", "RFI Number", "Description", "Detail Ref", "SEQ", "Trade Partner", "RFI Rec'd",
      "Due (+7 days)", "Due (ACC)", "Returned", "Days Held",
      "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)",
      "Response", "Engr", "SSK#", "version", "Addl Notes", "Drawing / Spec Impact",
      "INFO/NMA/ACD/RFI", "CCD #", "NMA/ACD #",
    ]);
  });

  it("dates become UTC-midnight Date objects; bad dates are blank", () => {
    expect(toExcelDate("2026-03-02").toISOString()).toBe("2026-03-02T00:00:00.000Z");
    expect(toExcelDate("2026-02-30")).toBeNull();
    expect(toExcelDate("03/02/2026")).toBeNull();
    expect(toExcelDate(null)).toBeNull();
  });

  it("rows in column order, sorted by RFI number, rows without inc3Log skipped", () => {
    const rows = buildInc3LogRows([
      { inc3Log: log() },
      { inc3Log: log({ "RFI Number": "310", _suggested: [] }) },
      { id: "no-log" },
      { inc3Log: log({ "RFI Number": "316" }) },
    ]);
    expect(rows.map((r) => r.values[1])).toEqual(["310", "316", "316.1"]);
    const v = rows[2].values;
    expect(v.length).toBe(INC3_LOG_COLUMNS.length);
    const at = (name) => v[INC3_LOG_COLUMNS.indexOf(name)];
    expect(at("Hot RFIs")).toBeNull();
    expect(at("RFI Rec'd")).toBeInstanceOf(Date);
    expect(at("Returned")).toBeNull();
    expect(at("Days Held")).toBe(8);
    expect(at("Engr")).toBe("JB");
    expect(at("CCD #")).toBeNull();
    expect(rows[2].suggested.has("INFO/NMA/ACD/RFI")).toBe(true);
    expect(rows[0].suggested.size).toBe(0);
    expect(buildInc3LogRows(null)).toEqual([]);
  });

  it("workbook round-trips: exact headers, real dates as MM/DD/YYYY, suggested cell marked", async () => {
    const rows = buildInc3LogRows([{ inc3Log: log() }]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"));
    const buf = await wb.xlsx.writeBuffer();
    const back = new Excel.Workbook();
    await back.xlsx.load(buf);
    const ws = back.getWorksheet("RFIs");
    expect(ws.getRow(1).values.slice(1)).toEqual(INC3_LOG_COLUMNS);
    const col = (name) => INC3_LOG_COLUMNS.indexOf(name) + 1;
    const rec = ws.getRow(2).getCell(col("RFI Rec'd"));
    expect(rec.value).toBeInstanceOf(Date);
    expect(rec.value.toISOString().slice(0, 10)).toBe("2026-03-02");
    expect(rec.numFmt).toBe("mm/dd/yyyy");
    const sug = ws.getRow(2).getCell(col("INFO/NMA/ACD/RFI"));
    expect(sug.value).toBe("ACD");
    expect(sug.font.italic).toBe(true);
    expect(ws.getRow(2).getCell(col("Engr")).font?.italic).toBeFalsy();
  });
});

describe("INC 3 log export names the shown group", () => {
  it("workbook subject says 'Show: <label>'; the RFIs header row stays the master sheet's", async () => {
    const rows = buildInc3LogRows([{ inc3Log: log() }]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { group: "closed" });
    const back = new Excel.Workbook();
    await back.xlsx.load(await wb.xlsx.writeBuffer());
    expect(back.subject).toBe("Show: Closed");
    expect(back.getWorksheet("RFIs").getRow(1).values.slice(1)).toEqual(INC3_LOG_COLUMNS);
    const legacy = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"));
    expect(legacy.subject || "").toBe("");
  });
});

describe("INC 3 log columns left blank (a field the log reads is missing)", () => {
  const MISSING = 'no field named "Trade Partner" in this project';
  const SEVERAL = 'several fields are named "CCD #, NMA/ACD #" in this project';
  const blankRow = { inc3Log: { ...log(), _blank: { "NMA/ACD #": SEVERAL, "Trade Partner": MISSING, "CCD #": SEVERAL } } };

  it("collects the columns in sheet order and words one warning grouped by reason", () => {
    const blank = blankInc3LogColumns([{ inc3Log: log() }, blankRow]);
    expect([...blank.keys()]).toEqual(["Trade Partner", "CCD #", "NMA/ACD #"]);
    expect(blankColumnsMessage(blank)).toBe(
      `Left blank in the INC 3 log: Trade Partner (${MISSING}); CCD #, NMA/ACD # (${SEVERAL}).`
    );
    expect(blankInc3LogColumns([{ inc3Log: { ...log(), _blank: {} } }]).size).toBe(0);
    expect(blankColumnsMessage(new Map())).toBe("");
  });

  it("the header of a blank column carries a note; header text unchanged", async () => {
    const rows = buildInc3LogRows([blankRow]);
    const blank = blankInc3LogColumns([blankRow]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { blank });
    const back = new Excel.Workbook();
    await back.xlsx.load(await wb.xlsx.writeBuffer());
    const ws = back.getWorksheet("RFIs");
    expect(ws.getRow(1).values.slice(1)).toEqual(INC3_LOG_COLUMNS);
    const note = (c) => ws.getRow(1).getCell(INC3_LOG_COLUMNS.indexOf(c) + 1).note;
    const text = (n) => (typeof n === "string" ? n : (n?.texts || []).map((t) => t.text).join(""));
    expect(text(note("Trade Partner"))).toBe(`Left blank: ${MISSING}.`);
    expect(note("RFI Number")).toBeFalsy();
  });
});

describe("INC 3 log rounds (one row per RFI)", () => {
  const NOTE = "NYA answered this RFI 2 times: RFI Rec'd and Returned are from the first round, Response and Engr from the latest.";
  const rowsOf = (...items) => buildInc3LogRows(items);
  const numberCell = (wb, n) => wb.getWorksheet("RFIs").getRow(n).getCell(INC3_LOG_COLUMNS.indexOf("RFI Number") + 1);

  it("a row with _rounds 2 gets the RFI Number note, bold, and is listed in the header note and toast", () => {
    const rows = rowsOf(
      { inc3Log: log({ "RFI Number": "1392.1", _rounds: 2, _roundsNote: NOTE }) },
      { inc3Log: log({ "RFI Number": "316.1", _rounds: 1 }) }
    );
    const rounds = roundsSummary(rows);
    expect(rounds.answered).toEqual(["1392.1"]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { rounds });
    expect(numberCell(wb, 1).note).toContain("RFIs NYA answered more than once: 1392.1");
    const r1392 = [2, 3].map((n) => numberCell(wb, n)).find((c) => c.value === "1392.1");
    const r316 = [2, 3].map((n) => numberCell(wb, n)).find((c) => c.value === "316.1");
    expect(r1392.note).toBe(NOTE);
    expect(r1392.font).toEqual({ bold: true });
    expect(r316.note).toBeUndefined();
    expect(roundsToastText(rounds)).toBe("1 RFI was answered more than once; see the RFI Number note.");
  });

  it("_rounds 1 or missing: no note, no toast text", () => {
    const rows = rowsOf({ inc3Log: log({ _rounds: 1 }) }, { inc3Log: log({ "RFI Number": "317" }) });
    const rounds = roundsSummary(rows);
    expect(roundsHeaderNote(rounds)).toBe("");
    expect(roundsToastText(rounds)).toBe("");
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { rounds });
    expect(numberCell(wb, 1).note).toBeUndefined();
  });

  it("a back-with-NYA row gets the open-round note and is counted in the header note and toast", () => {
    const rows = rowsOf({ inc3Log: log({ _rounds: 1 }), _backWithNya: "2026-03-14T18:00:00Z" });
    const rounds = roundsSummary(rows);
    expect(rounds.back).toEqual(["316.1"]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { rounds });
    expect(numberCell(wb, 2).note).toContain("Back with NYA since 03/14/2026; a new round is open.");
    expect(numberCell(wb, 1).note).toContain("Back with NYA (round open): 316.1");
    expect(roundsToastText(rounds)).toBe("1 RFI is back with NYA for a new round.");
  });
});

describe("INC 3 log due column follows the project's RFI review time", () => {
  const BUSINESS5 = { days: 5, unit: "business", saved: true, header: "Due (+5 business days)" };
  const dueAt = INC3_LOG_COLUMNS.indexOf("Due (+7 days)") + 1;

  it("the header comes from the rows' meta.reviewTime; today's header otherwise", () => {
    expect(INC3_DUE_COLUMN).toBe("Due (+7 days)");
    expect(inc3DueHeader(BUSINESS5)).toBe("Due (+5 business days)");
    expect(inc3DueHeader({ days: 7, unit: "calendar", saved: false, header: "Due (+7 days)" })).toBe("Due (+7 days)");
    // an older server (no meta) or a malformed answer: today's header
    for (const bad of [undefined, null, {}, { header: "" }, { header: 7 }, "Due"]) {
      expect(inc3DueHeader(bad)).toBe(INC3_DUE_COLUMN);
    }
  });

  it("the workbook writes the due header; dates still read from the row's due slot", async () => {
    const rows = buildInc3LogRows([{ inc3Log: log() }]);
    const wb = buildInc3LogWorkbook(Excel, rows, new Date("2026-03-20T00:00:00Z"), { dueHeader: "Due (+5 business days)" });
    const back = new Excel.Workbook();
    await back.xlsx.load(await wb.xlsx.writeBuffer());
    const ws = back.getWorksheet("RFIs");
    expect(ws.getRow(1).getCell(dueAt).value).toBe("Due (+5 business days)");
    const due = ws.getRow(2).getCell(dueAt);
    expect(due.value.toISOString().slice(0, 10)).toBe("2026-03-09");
    expect(due.numFmt).toBe("mm/dd/yyyy");
    // every other header is the master sheet's
    const others = ws.getRow(1).values.slice(1).filter((_, j) => j !== dueAt - 1);
    expect(others).toEqual(INC3_LOG_COLUMNS.filter((h) => h !== "Due (+7 days)"));
  });

  it("exportInc3Log writes the answer's review time into the header", async () => {
    const headerOf = async (answer) => {
      const save = vi.fn();
      await exportInc3Log({ api: { get: async () => answer }, meta: { viewId: "v1", view: "INC 3" }, loadExcel: async () => Excel, save });
      const wb = new Excel.Workbook();
      await wb.xlsx.load(save.mock.calls[0][0]);
      return wb.getWorksheet("RFIs").getRow(1).getCell(dueAt).value;
    };
    expect(await headerOf({ items: [{ inc3Log: log() }], meta: { reviewTime: BUSINESS5 } })).toBe("Due (+5 business days)");
    // no meta (older server): today's header
    expect(await headerOf({ items: [{ inc3Log: log() }] })).toBe("Due (+7 days)");
  });
});
