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
  reviewBusinessDays: 21,
};
const DUE = "Due (+21 business days)";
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
  // Received (11-02) + 21 business days, from the server
  nyaReviewDue: "2026-12-01",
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
      "Due (+21 business days)", "Due (ACC)", "Returned", "Days Held", "Approval Response", "Addl Notes",
      "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
    ]);
  });

  it("OVERDUE when not returned and today is past the server's due date; the due date otherwise", () => {
    const today = "2026-12-06";
    const [open, back] = buildSubmittalLogRows(
      [row(), row({ id: "s2", number: "033100-02", respondedByNyaAt: "2026-11-10T18:00:00Z", daysHeld: 8, response: "Approved" })],
      { layout: LAYOUT, columns: COLUMNS, today }
    );
    expect(col(open, DUE)).toBe("OVERDUE");
    expect(col(back, DUE)).toEqual(new Date(Date.UTC(2026, 11, 1)));
    expect(col(back, "Rec'd")).toEqual(new Date(Date.UTC(2026, 10, 2)));
    expect(col(back, "Returned")).toEqual(new Date(Date.UTC(2026, 10, 10)));
    expect(col(back, "Approval Response")).toBe("Approved");
    expect(col(open, "Submittal No.")).toBe("033100-01");
    expect(col(open, "version")).toBe(1);
    expect(col(open, "Addl Notes")).toBe("Check w/c ratio");
    expect(col(open, "Engr")).toBe("AZ");
    // not yet past due: the date
    const [early] = buildSubmittalLogRows([row()], { layout: LAYOUT, columns: COLUMNS, today: "2026-11-10" });
    expect(col(early, DUE)).toEqual(new Date(Date.UTC(2026, 11, 1)));
  });

  it("the header's N comes from the rows (meta.reviewBusinessDays), not the layout", () => {
    expect(submittalLogHeaders(LAYOUT)[6]).toBe("Due (+21 business days)");
    expect(submittalLogHeaders(LAYOUT, 15)[6]).toBe("Due (+15 business days)");
    // the log's own header text is recognised too
    expect(submittalLogHeaders({ ...LAYOUT, headers: ["Rec'd", "Due (+21 days)"] }, 15)).toEqual(["Rec'd", "Due (+15 business days)"]);
    expect(submittalLogHeaders({ ...LAYOUT, reviewBusinessDays: 10 })[6]).toBe("Due (+10 business days)");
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
    expect(header.getCell(7).value).toBe("Due (+21 business days)");
    expect(String(header.getCell(8).note)).toContain("no open NYA review task in ACC");
    expect(String(header.getCell(7).note)).toContain("Rec'd + 21 business days (Mon-Fri, no holidays; this project's NYA review time)");
    expect(String(header.getCell(7).note)).toContain("Earlier revisions are never OVERDUE.");
    expect(String(header.getCell(3).note)).toBe("One row per revision, as ACC numbers them (rev 0 = first).");
    expect(ws.getRow(2).getCell(1).value).toBe("033100-01");
  });

  it("exports the shown group's rows, saved as Submittals_Log_<view>", async () => {
    const api = { get: vi.fn(async () => ({ items: [row(), row({ id: "s2", number: "033100-02" })], meta: { reviewBusinessDays: 21 } })) };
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

describe("Submittals log per revision", () => {
  const rev = (sid, r, over = {}) =>
    row({ id: `${sid}~${r}`, submittalId: sid, number: sid === "A" ? "033100-01" : "033100-02", revision: r, isCurrentRevision: true, ...over });

  it("an earlier revision is never OVERDUE; Days Held blank says why", () => {
    const earlier = rev("A", 0, { isCurrentRevision: false, daysHeld: null, respondedByNyaAt: null });
    const [r] = buildSubmittalLogRows([earlier], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(col(r, DUE)).toEqual(new Date(Date.UTC(2026, 11, 1)));
    expect(col(r, "Days Held")).toBeNull();
    expect(r._blank["Days Held"]).toBe("earlier revision, NYA never returned it");
    // the current row past due is OVERDUE
    const [cur] = buildSubmittalLogRows([rev("A", 1)], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(col(cur, DUE)).toBe("OVERDUE");
  });

  it("a missing nyaReviewDue (older server) leaves the due cell blank and says why", () => {
    const old = row();
    delete old.nyaReviewDue;
    const [r] = buildSubmittalLogRows([old], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(col(r, DUE)).toBeNull();
    expect(r._blank[DUE]).toBe("the server sent no NYA review due date; update the app");
    // no Rec'd: blank for the usual reason, no note
    const [none] = buildSubmittalLogRows([row({ receivedByNyaAt: null, nyaReviewDue: null })], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(none._blank[DUE]).toBeUndefined();
  });

  it("an earlier revision's blank Approval Response carries the row's reason", () => {
    const earlier = rev("A", 0, { isCurrentRevision: false, response: null, _blank: { response: "earlier revision: ACC keeps this only for the current review round" } });
    const [r] = buildSubmittalLogRows([earlier], { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(r._blank["Approval Response"]).toBe("earlier revision: ACC keeps this only for the current review round");
  });

  it("regroups each submittal's rows oldest revision first at its first place, as the log", () => {
    const input = [rev("B", 1), rev("B", 0), rev("A", 1), rev("A", 0)];
    const built = buildSubmittalLogRows(input, { layout: LAYOUT, columns: COLUMNS, today: "2026-12-06" });
    expect(built.map((b) => [b.number, col(b, "version")])).toEqual([
      ["033100-02", 0], ["033100-02", 1], ["033100-01", 0], ["033100-01", 1],
    ]);
    // rows without a submittal id keep their place
    const loose = buildSubmittalLogRows([row({ number: "X", revision: 2 }), row({ number: "Y", revision: 0 })], { layout: LAYOUT, today: "2026-12-06" });
    expect(loose.map((b) => b.number)).toEqual(["X", "Y"]);
  });

  it("layout says 21, the rows say 15: the header reads Due (+15 business days) and no ~ in any cell", async () => {
    const items = [rev("A", 1), rev("A", 0, { isCurrentRevision: false })];
    const api = { get: vi.fn(async () => ({ items, meta: { reviewBusinessDays: 15 } })) };
    const save = vi.fn();
    await exportSubmittalLog({
      api, meta: { view: "All submittals", viewId: "v" }, group: null, layout: LAYOUT, columns: COLUMNS,
      loadExcel: async () => ({ default: ExcelJS }), save, warn: vi.fn(), now: () => new Date("2026-12-06T18:00:00Z"),
    });
    expect(api.get.mock.calls[0][0]).toContain("nyaReviewDue");
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(save.mock.calls[0][0]);
    const ws = wb.getWorksheet("Submittals");
    expect(ws.getRow(1).getCell(7).value).toBe("Due (+15 business days)");
    expect([ws.getRow(2).getCell(3).value, ws.getRow(3).getCell(3).value]).toEqual([0, 1]);
    ws.eachRow((r) => r.eachCell((c) => expect(String(c.value ?? "")).not.toContain("~")));
  });
});
