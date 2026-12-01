import { describe, it, expect } from "vitest";
import { buildSheets } from "../exportSheets.js";

const fields = [
  { key: "title", label: "Title", type: "string", enabled: true, order: 2 },
  { key: "customIdentifier", label: "RFI#", type: "string", enabled: true, order: 1 },
  { key: "question", label: "Question", type: "string", enabled: false, order: 3 },
];
const base = {
  view: "INC 3",
  generatedAt: "2026-03-01T09:00:00Z",
  items: [{ id: "1", title: "T", customIdentifier: "R1", matchedBy: "inc", newState: "new" }],
  review: [],
  rejected: [],
  warnings: ["ACC disconnected"],
  sync: { running: false, lastIncrementalSuccessAt: null, lastFullSuccessAt: null, lastError: "boom", stale: true },
  counts: { items: 1, review: 0, rejected: 0, new: 1, updated: 0 },
};

describe("buildSheets", () => {
  it("two sheets when review empty", () => {
    const s = buildSheets(base, fields, { view: "INC 3", q: "x", exportedAt: "2026-03-02T00:00:00Z" });
    expect(s.map((x) => x.name)).toEqual(["Included", "About"]);
    expect(s[0].columns.map((c) => c.header)).toEqual(["RFI#", "Title", "New/Updated"]);
    expect(s[0].columns.every((c) => c.type)).toBe(true);
    expect(s[0].rows[0].newState).toBe("New");
  });

  it("three sheets with Reason when review non-empty; About carries warnings", () => {
    const d = { ...base, review: [{ id: "2", title: "U", customIdentifier: "R2", reason: "no dropdown" }] };
    const s = buildSheets(d, fields, { view: "INC 3", q: "" });
    expect(s.map((x) => x.name)).toEqual(["Included", "Needs review", "About"]);
    expect(s[1].columns.map((c) => c.header)).toContain("Reason");
    const about = s[2].rows;
    expect(about).toContainEqual({ item: "Warning", value: "ACC disconnected" });
    expect(about.find((r) => r.item === "View").value).toBe("INC 3");
    expect(about.find((r) => r.item === "Data generated at").value).toBe("03/01/2026 1:00 AM PT");
  });

  it("words the sync error code instead of exporting it", () => {
    const d = { ...base, sync: { ...base.sync, lastError: "sync_failed" } };
    const about = buildSheets(d, fields, {}).at(-1).rows;
    const value = about.find((r) => r.item === "Sync last error").value;
    expect(value).toMatch(/didn't finish/);
    expect(value).not.toMatch(/sync_failed/);
    const none = buildSheets({ ...base, sync: { ...base.sync, lastError: null } }, fields, {}).at(-1).rows;
    expect(none.find((r) => r.item === "Sync last error").value).toBe("");
  });

  it("rows carry readable status and reason labels", () => {
    const d = {
      ...base,
      items: [{ id: "1", status: "openRev1", matchedBy: "type, title~INC3x" }],
      review: [{ id: "2", status: "answered", matchedBy: "dropdown", reason: "dropdown = INC 3; title disagrees" }],
    };
    const [included, review] = buildSheets(d, fields, { exportedAt: new Date("2026-03-02T00:00:00Z") });
    expect(included.rows[0].status).toBe("Open (Rev. 1)");
    expect(review.rows[0].status).toBe("Answered");
    expect(review.rows[0].reason).toBe("Increment field: INC 3; Title disagrees");
    expect(d.items[0].status).toBe("openRev1"); // source rows untouched
  });

  it("Flags column (labels) when the view defines flags", () => {
    const d = {
      ...base,
      flagDefs: [{ key: "impacting_field", label: "Impacting work in field", color: "orange", active: true }],
      items: [{ ...base.items[0], flags: ["impacting_field"] }, { id: "9", flags: [] }],
      review: [{ id: "2", title: "U", customIdentifier: "R2", reason: "x", flags: ["impacting_field"] }],
    };
    const s = buildSheets(d, fields, { view: "INC 3" });
    expect(s[0].columns.map((c) => c.header)).toEqual(["RFI#", "Title", "Flags", "New/Updated"]);
    expect(s[0].rows.map((r) => r.__flags)).toEqual(["Impacting work in field", ""]);
    expect(s[1].columns.map((c) => c.header)).toContain("Flags");
    expect(s[1].rows[0].__flags).toBe("Impacting work in field");
  });
});
