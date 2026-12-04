// The INC 3 log export asks the same endpoint as the shown list, with the shown group, and
// exports exactly the rows that group returns.
import { describe, it, expect, vi } from "vitest";
import { buildInc3LogRows, exportInc3Log, fetchInc3LogRows } from "@/lib/inc3LogExport";
import { exportGroupOf } from "@/lib/viewGroups";

const logRow = (n) => ({ id: `id-${n}`, inc3Log: { "RFI Number": String(n) } });
const DEFAULT_ROWS = [logRow(101), logRow(102)];
const CLOSED_ROWS = [logRow(7), logRow(9)];
const ALL_ROWS = [logRow(7), logRow(9), logRow(101), logRow(102)];

function mockApi() {
  return {
    get: vi.fn(async (url) => {
      const group = new URLSearchParams(url.split("?")[1] || "").get("group");
      return { items: group === "closed" ? CLOSED_ROWS : group === "all" ? ALL_ROWS : DEFAULT_ROWS };
    }),
  };
}

const numbers = (items) => buildInc3LogRows(items).map((r) => r.values[1]);

describe("fetchInc3LogRows", () => {
  it("saved view, group closed: rows endpoint by id carries the group; only that group's rows", async () => {
    const api = mockApi();
    const items = await fetchInc3LogRows(api, { view: "INC 3", viewId: "inc-3", byId: true, q: "roof", group: "closed" });
    const [url, opts] = api.get.mock.calls[0];
    expect(url).toBe("/views/inc-3/rows?q=roof&fields=inc3Log&group=closed");
    expect(opts.timeoutMs).toBeGreaterThan(0);
    expect(numbers(items)).toEqual(["7", "9"]);
  });

  it("group all by name carries the group", async () => {
    const api = mockApi();
    const items = await fetchInc3LogRows(api, { view: "INC 3", byId: false, q: "", group: "all" });
    expect(api.get.mock.calls[0][0]).toBe("/views/INC%203?fields=inc3Log&group=all");
    expect(numbers(items)).toEqual(["7", "9", "101", "102"]);
  });

  it("default group (or none, legacy) leaves the group out", async () => {
    const api = mockApi();
    const items = await fetchInc3LogRows(api, { view: "inc-3", viewId: "inc-3", byId: true, group: "with_nya" });
    expect(api.get.mock.calls[0][0]).toBe("/views/inc-3/rows?fields=inc3Log");
    expect(numbers(items)).toEqual(["101", "102"]);
    await fetchInc3LogRows(api, { view: "INC 3", group: null });
    expect(api.get.mock.calls[1][0]).toBe("/views/INC%203?fields=inc3Log");
  });
});

describe("ExportButton INC 3 log export", () => {
  const loadExcel = () => import("exceljs");
  const now = () => new Date(2026, 11, 3, 9, 30);

  it("a saved view shown as Closed: asks by id with group=closed, file named Closed", async () => {
    const api = mockApi();
    const save = vi.fn();
    const n = await exportInc3Log({
      api, data: { view: "INC 3 (shown)" }, meta: { view: "INC 3", viewId: "inc-3", byId: true, q: "" },
      group: "closed", loadExcel, save, now,
    });
    expect(n).toBe(2);
    expect(api.get.mock.calls[0][0]).toBe("/views/inc-3/rows?fields=inc3Log&group=closed");
    expect(save).toHaveBeenCalledTimes(1);
    const [buffer, name] = save.mock.calls[0];
    expect(buffer.byteLength).toBeGreaterThan(0);
    expect(name).toMatch(/^INC3_Log_INC_3_Closed_.+\.xlsx$/);
  });

  it("legacy (no group): by name, no group in the request or the file name", async () => {
    const api = mockApi();
    const save = vi.fn();
    await exportInc3Log({ api, data: { view: "INC 3" }, meta: { view: "INC 3", byId: false }, group: null, loadExcel, save, now });
    expect(api.get.mock.calls[0][0]).toBe("/views/INC%203?fields=inc3Log");
    expect(save.mock.calls[0][1]).not.toMatch(/Closed|With_NYA|Open_with|_All_/);
  });

  it("nothing to export: nothing saved", async () => {
    const api = { get: vi.fn(async () => ({ items: [] })) };
    const save = vi.fn();
    expect(await exportInc3Log({ api, data: {}, meta: { view: "INC 3" }, group: "closed", loadExcel, save, now })).toBe(0);
    expect(save).not.toHaveBeenCalled();
  });
});

describe("exportGroupOf (MainPage: the group exports follow)", () => {
  const COUNTS = { with_nya: 1, open_other: 0, closed: 2, all: 3 };
  it("the response's group, else the asked one, when the response has groups", () => {
    expect(exportGroupOf(COUNTS, { group: "closed" }, "with_nya")).toBe("closed");
    expect(exportGroupOf(COUNTS, {}, "all")).toBe("all");
  });
  it("legacy rows (no groups): none", () => {
    expect(exportGroupOf(null, { group: "closed" }, "closed")).toBeNull();
  });
});

describe("INC 3 log export warns about blank columns", () => {
  it("rows with _blank: warn is called once with the columns; none: not called", async () => {
    const why = 'no field named "Trade Partner" in this project';
    const api = { get: vi.fn(async () => ({ items: [{ id: "a", inc3Log: { "RFI Number": "1", _blank: { "Trade Partner": why } } }] })) };
    const warn = vi.fn();
    const loadExcel = () => import("exceljs");
    expect(await exportInc3Log({ api, data: { view: "INC 3" }, meta: { view: "INC 3" }, loadExcel, save: vi.fn(), warn })).toBe(1);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn.mock.calls[0][0]).toBe(`Left blank in the INC 3 log: Trade Partner (${why}).`);
    const quiet = vi.fn();
    await exportInc3Log({ api: mockApi(), data: { view: "INC 3" }, meta: { view: "INC 3" }, loadExcel, save: vi.fn(), warn: quiet });
    expect(quiet).not.toHaveBeenCalled();
  });
});
