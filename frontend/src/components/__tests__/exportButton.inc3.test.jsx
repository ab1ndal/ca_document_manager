// The INC 3 log export asks the same endpoint as the shown list, with the shown group, and
// exports exactly the rows that group returns.
import { describe, it, expect, vi } from "vitest";
import { buildInc3LogRows, fetchInc3LogRows } from "@/lib/inc3LogExport";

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
