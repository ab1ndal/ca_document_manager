import { describe, it, expect } from "vitest";
import { formatCell, makeExportFormatter } from "../cellFormat.js";

const lookups = {
  people: { U1: "Ann Lee", U2: "Bo Chu" },
  locations: { l1: "Level 1 › Area A" },
};
const assignees = [{ id: "U1", type: "user" }, { id: "R9", type: "role" }, { id: "U3", type: "user" }];

describe("formatCell (table cells and column filters)", () => {
  const f = (value, type, key = "x") => formatCell(value, { key, type }, lookups);
  it("userId -> name, else Unknown user", () => {
    expect(f("U1", "userId")).toBe("Ann Lee");
    expect(f("ZZ", "userId")).toBe("Unknown user");
  });
  it("userList -> names joined", () =>
    expect(f(assignees, "userList")).toBe("Ann Lee, Role, Unknown user"));
  it("list -> joined", () => expect(f(["Structural", "Civil"], "list")).toBe("Structural, Civil"));
  it("locationList -> location names", () =>
    expect(f(["l1", "l2"], "locationList")).toBe("Level 1 › Area A, l2"));
  it("empty lists show a dash", () => {
    expect(f([], "userList")).toBe("-");
    expect(f(null, "list")).toBe("-");
  });
  it("untyped arrays do not show [object Object]", () =>
    expect(f([{ id: "a" }, { name: "B" }], "string")).toBe("a, B"));
  it("keeps the existing types", () => {
    expect(f("openRev1", "string", "status")).toBe("Open (Rev. 1)");
    expect(f(3, "int")).toBe("3");
    expect(f(true, "boolean")).toBe("Yes");
    expect(f("2026-11-25", "date")).toBe("11/25/2026");
  });
  it("works before lookups load", () =>
    expect(formatCell(assignees, { type: "userList" }, undefined)).toBe(
      "Unknown user, Role, Unknown user"
    ));
});

describe("makeExportFormatter (Excel)", () => {
  const fmt = makeExportFormatter(lookups);
  it("formats the new types like the table", () => {
    expect(fmt(assignees, "userList")).toBe("Ann Lee, Role, Unknown user");
    expect(fmt(["Structural"], "list")).toBe("Structural");
    expect(fmt(["l1"], "locationList")).toBe("Level 1 › Area A");
    expect(fmt("U2", "userid")).toBe("Bo Chu");
    expect(fmt([], "userList")).toBe("-");
  });
  it("names response authors via lookups", () => {
    const out = fmt([{ createdBy: "U1", text: "See detail 4", status: "answered" }], "array[object]");
    expect(out).toContain("Ann Lee: See detail 4");
    expect(fmt([{ createdBy: "Q7", text: "x" }], "array[object]")).toContain("Unknown user: x");
  });
});

describe("date custom fields stored as epoch milliseconds", () => {
  it("table and export show the calendar date, not the number", () => {
    const field = { key: "aaaaaaaa-0000-4000-8000-000000000004", type: "date" };
    expect(formatCell(1793318400000, field, {})).toBe("10/30/2026");
    expect(formatCell("2026-10-30", field, {})).toBe("10/30/2026");
    expect(makeExportFormatter({})(1793318400000, "date")).toBe("10/30/2026");
  });
});
