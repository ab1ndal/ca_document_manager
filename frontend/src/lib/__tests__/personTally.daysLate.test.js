import { describe, it, expect } from "vitest";
import { withDaysLate } from "../personTally.js";

describe("withDaysLate", () => {
  const rows = [{ id: "a" }, { id: "b" }, { id: "c" }, { id: 4 }];

  it("tags rows in the map and orders them worst first, the rest after in original order", () => {
    const out = withDaysLate(rows, { a: 2, b: 10 });
    expect(out.map((r) => r.id)).toEqual(["b", "a", "c", 4]);
    expect(out[0]._daysLate).toBe(10);
    expect(out[1]._daysLate).toBe(2);
    expect(out[2]._daysLate).toBeUndefined();
  });

  it("keeps original order on ties and matches numeric ids by string", () => {
    const out = withDaysLate(rows, { c: 3, 4: 3 });
    expect(out.map((r) => r.id)).toEqual(["c", 4, "a", "b"]);
  });

  it("does not mutate the input rows", () => {
    withDaysLate(rows, { a: 2 });
    expect(rows[0]._daysLate).toBeUndefined();
  });

  it("returns the same array without a map", () => {
    expect(withDaysLate(rows, null)).toBe(rows);
  });
});
