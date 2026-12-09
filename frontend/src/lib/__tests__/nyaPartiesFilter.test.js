import { describe, it, expect } from "vitest";
import {
  compact,
  filterParties,
  isFiltering,
  isUnnamed,
  kindCounts,
  kindsKnown,
  matchesQuery,
  partyKind,
  resultCountText,
} from "../nyaPartiesFilter";

const O = [
  { ref: "0.v", name: "Unnamed company 1", seenWith: ["Jane Doe"], examples: ["00110"] },
  { ref: "1.v", name: "Schuff Steel", seenWith: [], examples: ["05 12 00-3"] },
  { ref: "2.v", name: "Unnamed role 1", seenWith: ["Raj Patel"], examples: [] },
  { ref: "3.v", name: "Ann Lee", seenWith: [], examples: ["00500"] },
];

describe("nyaPartiesFilter", () => {
  it("compacts case and spaces", () => {
    expect(compact("  Jane  DOE ")).toBe("janedoe");
  });

  it("matches the name, seen-with names and examples, case- and space-insensitive", () => {
    expect(matchesQuery(O[0], "jane doe")).toBe(true);
    expect(matchesQuery(O[0], "JANEDOE")).toBe(true);
    expect(matchesQuery(O[0], "001 10")).toBe(true);
    expect(matchesQuery(O[1], "051200")).toBe(true);
    expect(matchesQuery(O[1], "schuff 05")).toBe(true);
    expect(matchesQuery(O[1], "raj")).toBe(false);
    expect(matchesQuery(O[1], "   ")).toBe(true);
  });

  it("tells unnamed placeholders and their kind; named ones only from a server kind", () => {
    expect(isUnnamed(O[0])).toBe(true);
    expect(isUnnamed(O[1])).toBe(false);
    expect(partyKind(O[0])).toBe("company");
    expect(partyKind(O[2])).toBe("role");
    expect(partyKind({ name: "Unnamed person 12" })).toBe("user");
    expect(partyKind(O[1])).toBeNull();
    expect(partyKind({ ...O[1], kind: "company" })).toBe("company");
    expect(kindsKnown(O)).toBe(false);
    expect(kindsKnown([O[0], O[2]])).toBe(true);
    expect(kindsKnown([])).toBe(false);
  });

  it("counts kinds over the search matches", () => {
    expect(kindCounts(O, "")).toEqual({ all: 4, company: 1, role: 1, user: 0 });
    expect(kindCounts(O, "raj")).toEqual({ all: 1, company: 0, role: 1, user: 0 });
  });

  it("lists named first and keeps the server order within each part", () => {
    const { shown, pinned, total, matching } = filterParties(O, new Set());
    expect(shown.map((o) => o.ref)).toEqual(["1.v", "3.v", "0.v", "2.v"]);
    expect(pinned).toEqual([]);
    expect([matching, total]).toEqual([4, 4]);
  });

  it("never drops a chosen option: the filtered-out ones are pinned", () => {
    const chosen = new Set(["0.v"]);
    const r = filterParties(O, chosen, { query: "ann" });
    expect(r.shown.map((o) => o.ref)).toEqual(["3.v"]);
    expect(r.pinned.map((o) => o.ref)).toEqual(["0.v"]);
    expect(resultCountText(r, true)).toBe("1 of 4");
  });

  it("filters by kind, selected only and named only", () => {
    const chosen = new Set(["3.v"]);
    expect(filterParties(O, chosen, { kind: "role" }).shown.map((o) => o.ref)).toEqual(["2.v"]);
    expect(filterParties(O, chosen, { selectedOnly: true }).shown.map((o) => o.ref)).toEqual(["3.v"]);
    expect(filterParties(O, chosen, { hideUnnamed: true }).shown.map((o) => o.ref)).toEqual(["1.v", "3.v"]);
    expect(filterParties(undefined, chosen).total).toBe(0);
  });

  it("says whether anything filters and the count", () => {
    expect(isFiltering({ query: " ", kind: "all" })).toBe(false);
    expect(isFiltering({ query: "x" })).toBe(true);
    expect(isFiltering({ kind: "role" })).toBe(true);
    expect(isFiltering({ hideUnnamed: true })).toBe(true);
    expect(resultCountText({ matching: 4, total: 4 }, false)).toBe("4");
  });
});

describe("server fallback names without a number", () => {
  it("counts them as unnamed and reads their kind", () => {
    for (const [name, kind] of [["Unnamed company", "company"], ["Unnamed role", "role"], ["Unnamed person", "user"]]) {
      expect(isUnnamed({ name })).toBe(true);
      expect(partyKind({ name })).toBe(kind);
    }
    expect(isUnnamed({ name: "Unnamed companyX" })).toBe(false);
  });
});
