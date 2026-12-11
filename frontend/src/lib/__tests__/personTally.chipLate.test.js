import { describe, it, expect } from "vitest";
import { chipLateName } from "../personTally";

describe("chipLateName", () => {
  it("carries the visible late words", () => {
    expect(chipLateName({ label: "Ana Zhou (AZ)", overdue: 1 }, "RFIs")).toBe("Ana Zhou (AZ): 1 late (overdue). Show these RFIs");
  });
  it("keeps the status marker", () => {
    expect(chipLateName({ label: "Ana Zhou (AZ)", status: "inactive", overdue: 2 })).toBe("Ana Zhou (AZ) (inactive): 2 late (overdue). Show these RFIs");
  });
});
