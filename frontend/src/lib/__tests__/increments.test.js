import { describe, expect, it } from "vitest";
import { DEFAULT_INCREMENT, INCREMENTS, toIncrement } from "../increments";

describe("increments", () => {
  it("lists INC 1-6 only", () => {
    expect(INCREMENTS).toEqual(["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6"]);
    expect(DEFAULT_INCREMENT).toBe("INC 1");
  });
  it("keeps known views", () => expect(toIncrement("INC 4")).toBe("INC 4"));
  it("falls back to INC 1 for the retired Custom Search and unknown values", () => {
    expect(toIncrement("Custom Search")).toBe("INC 1");
    expect(toIncrement(undefined)).toBe("INC 1");
    expect(toIncrement("INC 7")).toBe("INC 1");
  });
});
