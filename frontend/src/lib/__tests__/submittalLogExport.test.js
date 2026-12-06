import { describe, it, expect, vi } from "vitest";
import ExcelJS from "exceljs";
import {
  SUBMITTAL_LOG_HEADERS,
  buildSubmittalLog,
  buildSubmittalLogRows,
  exportSubmittalLog,
  submittalLogHeaders,
} from "../submittalLogExport.js";

const LAYOUT = {
  id: "inc3-submittals",
  name: "Submittals log",
  headers: [...SUBMITTAL_LOG_HEADERS],
  team: ["Addl Notes", "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD"],
  overridable: [],
  mapping: { "Addl Notes": { key: "nya:notes" }, Engr: { key: "nya:engr" } },
  notInLayout: [],
  reviewDays: 21,
};
const COLUMNS = [
  { key: "nya:notes", name: "Addl Notes", type: "notes" },
  { key: "nya:engr", name: "Engr", type: "text" },
];

const row = (over = {}) => ({
  id: "s1",
  number: "033100-01",
  specSection: "033100",
  revision: 1,
  priority: "High",
  title: "Concrete mix design",
  receivedByNyaAt: "2026-11-02T17:00:00Z",
  respondedByNyaAt: null,
  daysHeld: 34,
  nyaDueDate: "2026-11-20",
  response: null,
  "nya:notes": "Check w/c ratio",
  "nya:engr": "AZ",
  ...over,
});

const col = (built, header, headers = SUBMITTAL_LOG_HEADERS) => built.values[headers.indexOf(header)];

describe("Submittals log rows", () => {
  it("has the 16 headers of the sheet, in order", () => {
    expect(SUBMITTAL_LOG_HEADERS).toEqual([
      "Submittal No.", "Spec No.", "version", "Priority", "Description", "Rec'd",
      "Due (+21 days)", "Due (ACC)", "Returned", "Days Held", "Approval Response", "Addl Notes",
      "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
    ]);
  });

  it("OVERDUE when not returned and today is past Rec'd + 21; the due date otherwise", () => {
    const today = "2026-12-06";
    const [open, back] = buildSubmittalLogRows(
      [row(), row({ id: "s2", number: "033100-02", respondedByNyaAt: "2026-11-10T18:00:00Z", daysHeld: 8, response: "Approved" })],
      { layout: LAYOUT, columns: COLUMNS, today }
    );
    expect(col(open, "Due (+21 days)")).toBe("OVERDUE");
    expect(col(back, "Due (+21 days)")).toEqual(new Date(Date.UTC(2026, 10, 23)));
    expect(col(back, "Rec'd")).toEqual(new Date(Date.UTC(2026, 10, 2)));
    expect(col(back, "Returned")).toEqual(new Date(Date.UTC(2026, 10, 10)));
    expect(col(back, "Approval Response")).toBe("Approved");
    expect(col(open, "Submittal No.")).toBe("033100-01");
    expect(col(open, "version")).toBe(1);
    expect(col(open, "Addl Notes")).toBe("Check w/c ratio");
    expect(col(open, "Engr")).toBe("AZ");
    // not yet past due: the date
    const [early] = buildSubmittalLogRows([row()], { layout: LAYOUT, columns: COLUMNS, today: "2026-11-10" });
    expect(col(early, "Due (+21 days)")).toEqual(new Date(Date.UTC(2026, 10, 23)));
  });

  it("review days 14: the header reads Due (+14 days) and OVERDUE uses 14", () => {
    const layout = { ...LAYOUT, reviewDays: 14 };
    const headers = submittalLogHeaders(layout);
    expect(headers[6]).toBe("Due (+14 days)");
    const [r] = buildSubmittalLogRows([row()], { layout, columns: COLUMNS, today: "2026-11-17" });
    expect(r.values[6]).toBe("OVERDUE");
    const [r2] = buildSubmittalLogRows([row()], { layout, columns: COLUMNS, today: "2026-11-16" });
    expect(r2.values[6]).toEqual(new Date(Date.UTC(2026, 10, 16)));
  });

  it("no open NYA task: Due (ACC) blank and named in _blank, never the overall due date", () => {
    const [r] = buildSubmittalLogRows([row({ nyaDueDate: null, dueDate: "2026-12-01" })], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(col(r, "Due (ACC)")).toBeNull();
    expect(r._blank["Due (ACC)"]).toBe("no open NYA review task in ACC");
  });

  it("an unnumbered submittal leaves Submittal No. blank and says why", () => {
    const [r] = buildSubmittalLogRows([row({ number: null })], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(col(r, "Submittal No.")).toBeNull();
    expect(r._blank["Submittal No."]).toBeTruthy();
  });
});

describe("Submittals log workbook", () => {
  it("one Submittals sheet, the header notes for blank columns and the review days used", async () => {
    const rows = [row({ nyaDueDate: null })];
    const wb = buildSubmittalLog(rows, LAYOUT, { ExcelJS, columns: COLUMNS, exportedAt: new Date("2026-12-06T18:00:00Z") });
    const ws = wb.getWorksheet("Submittals");
    expect(ws).toBeTruthy();
    const header = ws.getRow(1);
    expect(header.getCell(7).value).toBe("Due (+21 days)");
    expect(String(header.getCell(8).note)).toContain("no open NYA review task in ACC");
    expect(String(header.getCell(7).note)).toContain("21 days");
    expect(ws.getRow(2).getCell(1).value).toBe("033100-01");
  });

  it("exports the shown group's rows, saved as Submittals_Log_<view>", async () => {
    const api = { get: vi.fn(async () => ({ items: [row(), row({ id: "s2", number: "033100-02" })] })) };
    const save = vi.fn();
    const warn = vi.fn();
    const n = await exportSubmittalLog({
      api, meta: { view: "INC 3", viewId: "sub-inc-3" }, group: null, layout: { ...LAYOUT, mapping: {} }, columns: COLUMNS,
      loadExcel: async () => ({ default: ExcelJS }), save, warn, now: () => new Date("2026-12-06T18:00:00Z"),
    });
    expect(n).toBe(2);
    expect(api.get.mock.calls[0][0]).toContain("sub-inc-3");
    expect(save.mock.calls[0][1]).toMatch(/^Submittals_Log_INC_3_.+\.xlsx$/);
    // team columns with no NYA column in this view: said
    expect(warn).toHaveBeenCalled();
  });
});
