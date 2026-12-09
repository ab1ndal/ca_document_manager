import { describe, it, expect } from "vitest";
import { ONLY_NEW, filterOnlyNew, isNewOrUpdated, onlyNewEmpty, onlyNewPref } from "../onlyNew.js";

describe("Only new and updated", () => {
  const rows = [
    { id: "a", newState: "new" },
    { id: "b", newState: "updated" },
    { id: "c", newState: null },
    { id: "d" },
  ];

  it("keeps only rows tagged New or Updated, all rows when off", () => {
    expect(filterOnlyNew(rows, true).map((r) => r.id)).toEqual(["a", "b"]);
    expect(filterOnlyNew(rows, false)).toBe(rows);
    expect(filterOnlyNew(null, true)).toEqual([]);
    expect(isNewOrUpdated({ newState: "seen" })).toBe(false);
  });

  it("words: the empty message, the per-view pref name", () => {
    expect(onlyNewEmpty({ countMany: "submittals" })).toBe(
      'Nothing new or updated for you in this view. Turn off "Only new and updated" to see all submittals.'
    );
    expect(onlyNewEmpty({}).endsWith(`"${ONLY_NEW}" to see all RFIs.`)).toBe(true);
    expect(onlyNewEmpty({ countMany: "RFIs" }, { highlighted: true })).toMatch(/^No highlighted RFIs are new or updated for you\./);
    expect(onlyNewPref("p1", "v3")).toBe("onlyNew:p1:v3");
    expect(onlyNewPref("p1", "v3")).not.toBe(onlyNewPref("p1", "v5"));
  });
});
