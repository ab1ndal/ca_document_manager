import { describe, it, expect, vi } from "vitest";
import ExcelJS from "exceljs";
import { buildViewWorkbook, cutNotesKeys, fullNotesData } from "../exportWorkbook.js";

const status = {
  id: "s", key: "nya:s", name: "NYA status", type: "choice",
  options: [{ id: "o1", label: "In review", retired: false }, { id: "o2", label: "Old", retired: true }],
};
const fields = [
  { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 1 },
  { key: "nya:s", label: "NYA status", type: "nya-choice", enabled: true, order: 2, internal: status },
  { key: "nya:d", label: "Due to PM", type: "nya-date", enabled: true, order: 3, internal: { id: "d", key: "nya:d", type: "date" } },
  { key: "nya:y", label: "Hot", type: "nya-yesno", enabled: true, order: 4, internal: { id: "y", key: "nya:y", type: "yesno" } },
  { key: "nya:n", label: "Notes", type: "nya-notes", enabled: true, order: 5, internal: { id: "n", key: "nya:n", type: "notes" } },
  { key: "nya:q", label: "Not loaded", type: "nya-choice", enabled: true, order: 6, notLoaded: true },
];
const data = {
  items: [
    { id: "r1", customIdentifier: "0001", "nya:s": "o2", "nya:d": "2026-03-14", "nya:y": false, "nya:n": "a\nb", "nya:q": "o1" },
    { id: "r2", customIdentifier: "0002" },
  ],
};

describe("buildViewWorkbook with NYA columns", () => {
  it("export formats choice label, yes/no, notes; a not-loaded choice never shows its id", () => {
    const wb = buildViewWorkbook(ExcelJS, data, fields, {}, { view: "INC 3" }, new Date("2026-12-05T12:00:00Z"));
    const ws = wb.getWorksheet("Included");
    const row = ws.getRow(2);
    expect(row.getCell(2).value).toBe("Old (retired)");
    expect(row.getCell(4).value).toBe("No");
    expect(row.getCell(5).value).toBe("a\nb");
    expect(row.getCell(6).value).toBe("Not loaded");
    expect(ws.getRow(3).getCell(2).value).toBe("-");
  });

  it("export writes NYA dates as Excel dates", () => {
    const wb = buildViewWorkbook(ExcelJS, data, fields, {}, { view: "INC 3" }, new Date());
    const cell = wb.getWorksheet("Included").getRow(2).getCell(3);
    expect(cell.value).toBeInstanceOf(Date);
    expect(cell.value.toISOString()).toBe("2026-03-14T00:00:00.000Z");
    expect(cell.numFmt).toBe("mm/dd/yyyy");
  });
});

describe("whole Notes for the export", () => {
  it("names the cut Notes keys of the loaded rows", () => {
    expect(cutNotesKeys({ items: [{ _internalTrunc: ["nya:n"] }], review: [{ _internalTrunc: ["nya:m", "nya:n"] }] })).toEqual(["nya:n", "nya:m"]);
    expect(cutNotesKeys({ items: [{}] })).toEqual([]);
  });

  it("no cut Notes: the loaded data, no request", async () => {
    const api = { get: vi.fn() };
    expect(await fullNotesData(api, data, fields, { viewId: "v1" }, null)).toBe(data);
    expect(api.get).not.toHaveBeenCalled();
  });

  it("cut Notes: re-reads the rows with nyaFull=true, same view, search, columns and group", async () => {
    const fresh = { items: [{ id: "r1", "nya:n": "x".repeat(900) }] };
    const api = { get: vi.fn(async () => fresh) };
    const cut = { items: [{ id: "r1", "nya:n": "x".repeat(200), _internalTrunc: ["nya:n"] }] };
    expect(await fullNotesData(api, cut, fields, { viewId: "v 1", q: "pile" }, "all")).toBe(fresh);
    const [url] = api.get.mock.calls[0];
    expect(url.startsWith("/views/v%201/rows?")).toBe(true);
    expect(url).toContain("nyaFull=true");
    expect(url).toContain("group=all");
    expect(url).toContain("q=pile");
    expect(decodeURIComponent(url)).toContain("nya:n");
  });
});
