import { describe, it, expect } from "vitest";
import ExcelJS from "exceljs";
import {
  INC3_LOG_COLUMNS,
  blankColumnsMessage,
  blankInc3LogColumns,
  buildInc3LogRows,
  buildInc3LogWorkbook,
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
    const wb = buildInc3LogWorkbook(ExcelJS, rows, new Date("2026-03-20T00:00:00Z"));
    const buf = await wb.xlsx.writeBuffer();
    const back = new ExcelJS.Workbook();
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
    const wb = buildInc3LogWorkbook(ExcelJS, rows, new Date("2026-03-20T00:00:00Z"), { group: "closed" });
    const back = new ExcelJS.Workbook();
    await back.xlsx.load(await wb.xlsx.writeBuffer());
    expect(back.subject).toBe("Show: Closed");
    expect(back.getWorksheet("RFIs").getRow(1).values.slice(1)).toEqual(INC3_LOG_COLUMNS);
    const legacy = buildInc3LogWorkbook(ExcelJS, rows, new Date("2026-03-20T00:00:00Z"));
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
    const wb = buildInc3LogWorkbook(ExcelJS, rows, new Date("2026-03-20T00:00:00Z"), { blank });
    const back = new ExcelJS.Workbook();
    await back.xlsx.load(await wb.xlsx.writeBuffer());
    const ws = back.getWorksheet("RFIs");
    expect(ws.getRow(1).values.slice(1)).toEqual(INC3_LOG_COLUMNS);
    const note = (c) => ws.getRow(1).getCell(INC3_LOG_COLUMNS.indexOf(c) + 1).note;
    const text = (n) => (typeof n === "string" ? n : (n?.texts || []).map((t) => t.text).join(""));
    expect(text(note("Trade Partner"))).toBe(`Left blank: ${MISSING}.`);
    expect(note("RFI Number")).toBeFalsy();
  });
});
