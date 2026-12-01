import { describe, it, expect } from "vitest";
import { activeFlagDefs, filterByFlags, flagCounts, isFlagged, rowFlagDefs, rowFlagLabels, toggleFlag, topFlagDef } from "../flags.js";

const defs = [
  { key: "impacting_field", label: "Impacting work in field", color: "orange", active: true },
  { key: "inc3_field_ccd", label: "INC 3 field — requires CCD", color: "orange", active: false },
];
const rows = [
  { id: "1", flags: ["impacting_field"] },
  { id: "2", flags: ["impacting_field", "inc3_field_ccd"] },
  { id: "3", flags: [] },
  { id: "4" },
  { id: "5", flags: ["gone_rule"] },
];

describe("flags", () => {
  it("active defs only", () => {
    expect(activeFlagDefs(defs).map((d) => d.key)).toEqual(["impacting_field"]);
    expect(activeFlagDefs(null)).toEqual([]);
  });

  it("row labels in definition order, unknown keys never shown raw", () => {
    expect(rowFlagLabels(rows[1], defs)).toEqual(["Impacting work in field", "INC 3 field — requires CCD"]);
    expect(rowFlagLabels(rows[4], defs)).toEqual([]);
    expect(rowFlagLabels(rows[3], defs)).toEqual([]);
    expect(rowFlagLabels({ flags: ["x"] }, [{ key: "x" }])).toEqual(["Flagged"]);
  });

  it("isFlagged", () => {
    expect(rows.map(isFlagged)).toEqual([true, true, false, false, true]);
  });

  it("counts per definition", () => {
    expect(flagCounts(rows, defs)).toEqual({ impacting_field: 2, inc3_field_ccd: 1 });
    expect(flagCounts(null, defs)).toEqual({ impacting_field: 0, inc3_field_ccd: 0 });
  });

  it("filter by any selected flag; nothing selected = all", () => {
    expect(filterByFlags(rows, []).length).toBe(5);
    expect(filterByFlags(rows, ["inc3_field_ccd"]).map((r) => r.id)).toEqual(["2"]);
    expect(filterByFlags(rows, ["impacting_field", "inc3_field_ccd"]).map((r) => r.id)).toEqual(["1", "2"]);
    expect(filterByFlags(null, ["x"])).toEqual([]);
  });

  it("toggle", () => {
    expect(toggleFlag([], "a")).toEqual(["a"]);
    expect(toggleFlag(["a", "b"], "a")).toEqual(["b"]);
    expect(toggleFlag(undefined, "a")).toEqual(["a"]);
  });

  it("rowFlagDefs keeps def order, skips inactive and unknown keys", () => {
    const d = [
      { key: "b", label: "B", color: "red", active: true },
      { key: "off", label: "Off", color: "red", active: false },
      { key: "a", label: "A", color: "blue", active: true },
    ];
    const row = { flags: ["a", "off", "gone", "b"] };
    expect(rowFlagDefs(row, d).map((x) => x.key)).toEqual(["b", "a"]);
    expect(rowFlagDefs({ flags: [] }, d)).toEqual([]);
    expect(rowFlagDefs({}, null)).toEqual([]);
  });

  it("topFlagDef is the first def the row carries", () => {
    const d = [
      { key: "b", label: "B", color: "red", active: true },
      { key: "a", label: "A", color: "blue", active: true },
    ];
    expect(topFlagDef({ flags: ["a", "b"] }, d).key).toBe("b");
    expect(topFlagDef({ flags: ["a"] }, d).key).toBe("a");
    expect(topFlagDef({ flags: [] }, d)).toBeNull();
  });
});
