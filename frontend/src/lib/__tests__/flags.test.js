import { describe, it, expect } from "vitest";
import { activeFlagDefs, filterByFlags, flagChip, flagCounts, flagName, isFlagged, rowFlagDefs, toggleFlag, topFlagDef } from "../flags.js";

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

  it("row defs: active only, definition order, unknown keys skipped", () => {
    expect(rowFlagDefs(rows[1], defs).map((d) => d.key)).toEqual(["impacting_field"]);
    expect(rowFlagDefs(rows[4], defs)).toEqual([]);
    expect(rowFlagDefs(rows[3], defs)).toEqual([]);
  });

  it("chip model gives every chip a name and a colour name; unlabeled reads Highlight", () => {
    const chips = rowFlagDefs(rows[0], defs).map(flagChip);
    expect(chips.map((c) => [c.name, c.color.name])).toEqual([["Impacting work in field", "Orange"]]);
    expect(chips[0].color.marker).toBe("#f54900");
    expect(flagName({ key: "x" })).toBe("Highlight");
    expect(flagChip({ key: "x", color: "nope" })).toMatchObject({ name: "Highlight", color: { id: "gray" } });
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
