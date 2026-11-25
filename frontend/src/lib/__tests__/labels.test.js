import { describe, it, expect } from "vitest";
import { matchedByLabel, reasonLabel, statusLabel, userName } from "../labels.js";

describe("statusLabel", () => {
  it("maps ACC enums", () => {
    expect(statusLabel("openRev1")).toBe("Open (Rev. 1)");
    expect(statusLabel("openRev2")).toBe("Open (Rev. 2)");
    expect(statusLabel("open")).toBe("Open");
    expect(statusLabel("answered")).toBe("Answered");
    expect(statusLabel("closed")).toBe("Closed");
  });
  it("is case-insensitive", () => expect(statusLabel("OPENREV1")).toBe("Open (Rev. 1)"));
  it("humanizes unknown values", () => {
    expect(statusLabel("inReview")).toBe("In review");
    expect(statusLabel("pending_approval")).toBe("Pending approval");
  });
  it("empty stays empty", () => {
    expect(statusLabel(null)).toBe("");
    expect(statusLabel("")).toBe("");
  });
});

describe("matchedByLabel", () => {
  it("maps classifier sources", () => {
    expect(matchedByLabel("type")).toBe("RFI type");
    expect(matchedByLabel("dropdown, title")).toBe("Increment field, Title");
    expect(matchedByLabel("text")).toBe("Search text");
  });
  it("shows typo-only matches as near matches", () =>
    expect(matchedByLabel("title~INC3x")).toBe("Title (near match: INC3x)"));
  it("empty stays empty", () => expect(matchedByLabel("")).toBe(""));
});

describe("reasonLabel", () => {
  it("renames the leading source of each segment", () => {
    expect(reasonLabel("dropdown = INC 3; title disagrees")).toBe("Increment field: INC 3; Title disagrees");
    expect(reasonLabel("type = INC 3 - Structural RFI; type names INC 3")).toBe(
      "RFI type: INC 3 - Structural RFI; RFI type names INC 3"
    );
  });
  it("leaves other segments readable", () => {
    expect(reasonLabel("question only")).toBe("Question only");
    expect(reasonLabel("typo-only title")).toBe("Typo-only title");
    expect(reasonLabel("signals changed")).toBe("Signals changed");
  });
  it("does not touch words inside values", () =>
    expect(reasonLabel("title = INC 3 type tag")).toBe("Title: INC 3 type tag"));
});

describe("userName", () => {
  const map = { ABC: "Jane Doe" };
  it("maps known IDs", () => expect(userName("ABC", map)).toBe("Jane Doe"));
  it("marks unknown IDs", () => expect(userName("XYZ", map)).toBe("ID: XYZ"));
  it("empty stays empty", () => expect(userName(null, map)).toBe(""));
});
