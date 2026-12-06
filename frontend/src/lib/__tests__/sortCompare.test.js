import { describe, it, expect } from "vitest";
import {
  compareKeys,
  latestResponseTime,
  makeFieldComparator,
  makeTextComparator,
  sortKey,
} from "../sortCompare.js";

const lookups = { people: { U1: "zoe Adams", U2: "Bo Chu", U3: "ann Lee" }, locations: {} };

// Sort like AG Grid: the comparator's result is inverted for a descending sort.
const sortWith = (cmp, values, desc = false) =>
  [...values].sort((a, b) => (desc ? -1 : 1) * cmp(a, b, null, null, desc));

describe("sortKey", () => {
  it("dates sort by time, numbers numerically, booleans as 0/1", () => {
    expect(sortKey("2026-01-02T00:00:00Z", { type: "datetime" })).toBe(Date.parse("2026-01-02T00:00:00Z"));
    expect(sortKey("12", { type: "int" })).toBe(12);
    expect(sortKey(true, { type: "boolean" })).toBe(1);
    expect(sortKey(false, { type: "boolean" })).toBe(0);
  });
  it("blanks and dashes are null", () => {
    expect(sortKey(null, { type: "string" })).toBeNull();
    expect(sortKey("", { type: "userId" })).toBeNull();
    expect(sortKey([], { type: "userList" }, lookups)).toBeNull();
    expect(sortKey("-", { type: "string" })).toBeNull();
  });
  it("people sort by their shown name", () =>
    expect(sortKey("U2", { type: "userId" }, lookups)).toBe("Bo Chu"));
});

describe("latestResponseTime", () => {
  it("takes the latest updatedAt/createdAt", () => {
    expect(
      latestResponseTime([
        { createdAt: "2026-01-01T00:00:00Z" },
        { createdAt: "2026-01-02T00:00:00Z", updatedAt: "2026-03-01T00:00:00Z" },
      ])
    ).toBe(Date.parse("2026-03-01T00:00:00Z"));
    expect(latestResponseTime([])).toBeNull();
    expect(latestResponseTime(null)).toBeNull();
  });
});

describe("compareKeys", () => {
  it("keeps blanks last in both directions", () => {
    expect(compareKeys(null, "a", false)).toBeGreaterThan(0);
    expect(compareKeys(null, "a", true)).toBeLessThan(0); // AG Grid inverts it -> still last
    expect(compareKeys(null, null)).toBe(0);
  });
});

describe("makeFieldComparator", () => {
  it("text: case-insensitive, natural numbers, blanks last", () => {
    const cmp = makeFieldComparator({ key: "customIdentifier", type: "string" }, lookups);
    const values = ["RFI 10", null, "rfi 9", "RFI 1", "-"];
    expect(sortWith(cmp, values)).toEqual(["RFI 1", "rfi 9", "RFI 10", null, "-"]);
    expect(sortWith(cmp, values, true).slice(0, 3)).toEqual(["RFI 10", "rfi 9", "RFI 1"]);
    expect(sortWith(cmp, values, true).slice(3)).toEqual([null, "-"]);
  });

  it("people: by name, not by id", () => {
    const cmp = makeFieldComparator({ key: "managerId", type: "userId" }, lookups);
    expect(sortWith(cmp, ["U1", "U2", "U3", null])).toEqual(["U3", "U2", "U1", null]);
  });

  it("people lists: by the joined names", () => {
    const cmp = makeFieldComparator({ key: "assignedTo", type: "userList" }, lookups);
    const a = [{ id: "U1", type: "user" }];
    const b = [{ id: "U3", type: "user" }];
    expect(sortWith(cmp, [a, [], b])).toEqual([b, a, []]);
  });

  it("dates by time (not MM/DD/YYYY text)", () => {
    const cmp = makeFieldComparator({ key: "dueDate", type: "date" }, lookups);
    expect(sortWith(cmp, ["2026-02-01", null, "2025-12-31", "2026-01-15"])).toEqual([
      "2025-12-31",
      "2026-01-15",
      "2026-02-01",
      null,
    ]);
  });

  it("numbers numerically", () => {
    const cmp = makeFieldComparator({ key: "n", type: "int" }, lookups);
    expect(sortWith(cmp, [10, 9, null, 100])).toEqual([9, 10, 100, null]);
  });

  it("booleans: No before Yes", () => {
    const cmp = makeFieldComparator({ key: "b", type: "boolean" }, lookups);
    expect(sortWith(cmp, [true, false, null])).toEqual([false, true, null]);
  });

  it("responses by latest response time", () => {
    const cmp = makeFieldComparator({ key: "responses", type: "array[object]" }, lookups);
    const old = [{ createdAt: "2026-01-01T00:00:00Z" }];
    const recent = [{ createdAt: "2025-01-01T00:00:00Z", updatedAt: "2026-05-01T00:00:00Z" }];
    expect(sortWith(cmp, [recent, [], old])).toEqual([old, recent, []]);
    expect(sortWith(cmp, [recent, [], old], true)).toEqual([recent, old, []]);
  });

  it("status by its label", () => {
    const cmp = makeFieldComparator({ key: "status", type: "string" }, lookups);
    const sorted = sortWith(cmp, ["openRev1", "closed", "draft"]);
    expect(sorted[0]).toBe("closed");
  });

  it("reads the lookups it was built with (rebuilt when they change)", () => {
    const field = { key: "managerId", type: "userId" };
    const before = makeFieldComparator(field, { people: {} });
    expect(before("U1", "U2")).toBe(0); // both "Unknown user"
    const after = makeFieldComparator(field, lookups);
    expect(after("U1", "U2")).toBeGreaterThan(0);
  });
});

describe("makeTextComparator", () => {
  it("New?/Highlights columns: by shown text, blanks last", () => {
    const shown = (v) => (v === "new" ? "New" : v === "updated" ? "Updated" : "");
    const cmp = makeTextComparator(shown);
    expect(sortWith(cmp, ["updated", null, "new"])).toEqual(["new", "updated", null]);
    expect(sortWith(cmp, ["updated", null, "new"], true)).toEqual(["updated", "new", null]);
    const flags = makeTextComparator();
    expect(sortWith(flags, ["b", "", "A"])).toEqual(["A", "b", ""]);
  });
});

describe("partylist sort (submittal parties)", () => {
  it("orders by the first name, folded; empty lists last", () => {
    const field = { key: "reviewers", type: "partylist" };
    const cmp = makeFieldComparator(field, lookups);
    const a = [{ name: "zoe Adams", isNya: false }];
    const b = [{ name: "Ann Lee", isNya: true }, { name: "Bo Chu" }];
    const none = [];
    expect(sortWith(cmp, [a, none, b])).toEqual([b, a, none]);
    expect(sortKey(b, field, lookups)).toBe("ann lee");
  });
});
