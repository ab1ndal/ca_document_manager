import { describe, it, expect } from "vitest";
import {
  chipCount, chipName, chipShort, filterIds, personChips, readPicks, resolvePicks, sharedRfis, statusParts,
  tallyColumns, writePicks,
} from "../personTally.js";

const col = (id, type, over = {}) => ({ id, name: id, type, scope: "project", itemKind: "rfi", ...over });

describe("tallyColumns", () => {
  it("live Person and Choice columns listable on the view, in order", () => {
    const cols = tallyColumns(
      [col("engr", "person"), col("old", "person", { archivedAt: "x" }), col("st", "choice"), col("mine", "choice", { scope: "view", viewId: "inc-3" }),
        col("theirs", "choice", { scope: "view", viewId: "inc-2" }), col("hot", "text"), col("sub", "choice", { itemKind: "submittal" })],
      "inc-3"
    );
    expect(cols.person.map((c) => c.id)).toEqual(["engr"]);
    expect(cols.status.map((c) => c.id)).toEqual(["st", "mine"]);
  });
});

describe("picks", () => {
  const cols = { person: [col("a", "person"), col("b", "person")], status: [col("Other", "choice"), col("x", "choice", { name: " NYA  Status " })] };
  it("defaults: the first Person column, the Choice column named NYA status", () => {
    expect(resolvePicks(cols, { person: null, status: null })).toEqual({ person: "a", status: "x" });
  });
  it("a remembered pick wins while it exists; none stays none", () => {
    expect(resolvePicks(cols, { person: "b", status: "Other" })).toEqual({ person: "b", status: "Other" });
    expect(resolvePicks(cols, { person: "gone", status: "none" })).toEqual({ person: "a", status: "" });
  });
  it("round-trips per view in storage (column ids only)", () => {
    const store = new Map();
    const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
    writePicks("p1", "inc-3", { person: "b", status: "none" }, storage);
    expect(readPicks("p1", "inc-3", storage)).toEqual({ person: "b", status: "none" });
    expect(readPicks("p1", "inc-4", storage)).toEqual({ person: null, status: null });
  });
});

describe("words", () => {
  const az = { label: "Ana Zhou (AZ)", initials: "AZ", status: "former", awaiting: 12, overdue: 3 };
  it("chip text and name", () => {
    expect(chipShort(az)).toBe("AZ");
    expect(chipShort({ label: "SCHUFF", initials: "SCHUFF" })).toBe("SCHUFF");
    expect(chipShort({ label: "Unassigned" })).toBe("Unassigned");
    expect(chipCount(az)).toBe("12 · 3 overdue");
    expect(chipCount({ awaiting: 9 })).toBe("9");
    expect(chipName(az)).toBe("Ana Zhou (AZ) (left NYA): 12 awaiting, 3 overdue. Show these RFIs");
  });
  it("status parts: options, retired only while held, unknown, no status", () => {
    const parts = statusParts({
      options: [{ label: "A", retired: false, count: 0, rfiIds: [] }, { label: "B", retired: true, count: 2, rfiIds: ["1", "2"] },
        { label: "C", retired: true, count: 0, rfiIds: [] }],
      unknown: { label: "Unknown option", count: 1, rfiIds: ["3"] },
      noValue: { label: "No status", count: 4, rfiIds: [] },
    });
    expect(parts.map((p) => `${p.label} ${p.count}`)).toEqual(["A 0", "B (retired) 2", "Unknown option 1", "No status 4"]);
  });
});

describe("filterIds", () => {
  const data = {
    person: {
      people: [{ personId: "p", label: "P", awaiting: 2, overdue: 1, rfiIds: ["1", "2"], overdueIds: ["2"] }],
      unassigned: { label: "Unassigned", awaiting: 0, answeredWaiting: 0, rfiIds: [] },
      answeredWaiting: { count: 1, rfiIds: ["9"] },
    },
    status: { options: [{ label: "A", count: 1, rfiIds: ["1"] }], noValue: { count: 0, rfiIds: [] } },
  };
  it("follows the entry in new counts; null when gone", () => {
    expect(filterIds(data, { key: "p:p", ids: [] })).toEqual(["1", "2"]);
    expect(filterIds(data, { key: "p:p", overdue: true, ids: [] })).toEqual(["2"]);
    expect(filterIds(data, { key: "answered", ids: [] })).toEqual(["9"]);
    expect(filterIds(data, { key: "s:A", ids: [] })).toEqual(["1"]);
    expect(filterIds(data, { key: "p:gone", ids: [] })).toBeNull();
    expect(filterIds(data, { key: "unassigned", ids: [] })).toBeNull();
  });
  it("chips leave out an empty Unassigned; shared RFIs are noticed", () => {
    expect(personChips(data.person).map((c) => c.key)).toEqual(["p:p"]);
    expect(sharedRfis([{ rfiIds: ["1"] }, { rfiIds: ["1", "2"] }])).toBe(true);
    expect(sharedRfis([{ rfiIds: ["1"] }, { rfiIds: ["2"] }])).toBe(false);
  });
});
