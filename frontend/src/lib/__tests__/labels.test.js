import { describe, it, expect } from "vitest";
import {
  formatLookupValue,
  listLabel,
  locationListLabel,
  matchedByLabel,
  reasonLabel,
  statusLabel,
  userListLabel,
  userName,
} from "../labels.js";

describe("statusLabel", () => {
  it("maps ACC enums", () => {
    expect(statusLabel("openRev1")).toBe("Open (Rev. 1)");
    expect(statusLabel("openRev2")).toBe("Open (Rev. 2)");
    expect(statusLabel("answeredManager")).toBe("Answered (Manager)");
    expect(statusLabel("answeredRev1")).toBe("Answered (Rev. 1)");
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
  it("marks unknown IDs", () => expect(userName("XYZ", map)).toBe("Unknown user"));
  it("works without a map", () => expect(userName("XYZ")).toBe("Unknown user"));
  it("empty stays empty", () => expect(userName(null, map)).toBe(""));
});

describe("userListLabel", () => {
  const people = { U1: "Ann Lee", R1: "Structural Engineer", C1: "HBW" };
  it("joins user names", () =>
    expect(userListLabel([{ id: "U1", type: "user" }, { id: "U2", type: "user" }], people)).toBe(
      "Ann Lee, Unknown user"
    ));
  it("names roles and companies, with the id only when there is no name", () => {
    expect(userListLabel([{ id: "R1", type: "role" }, { id: "C1", type: "company" }], people)).toBe(
      "Structural Engineer, HBW"
    );
    expect(userListLabel([{ id: "R9", type: "role" }, { id: "C9", type: "company" }], people)).toBe(
      "Role, Company"
    );
    expect(userListLabel([{ id: "R8", type: "role", name: "Architect" }], people)).toBe("Architect");
  });
  it("accepts plain ids and a single object", () => {
    expect(userListLabel(["U1"], people)).toBe("Ann Lee");
    expect(userListLabel({ id: "U1", type: "user" }, people)).toBe("Ann Lee");
  });
  it("empty stays empty", () => {
    expect(userListLabel([], people)).toBe("");
    expect(userListLabel(null, people)).toBe("");
  });
});

describe("listLabel", () => {
  it("joins", () => expect(listLabel(["Structural", "Civil"])).toBe("Structural, Civil"));
  it("passes strings through", () => expect(listLabel("Structural")).toBe("Structural"));
  it("skips blanks", () => expect(listLabel(["A", "", null, "B"])).toBe("A, B"));
  it("empty stays empty", () => expect(listLabel(null)).toBe(""));
});

describe("locationListLabel", () => {
  const locations = { l1: "Level 1 › Area A" };
  it("maps ids and objects; unknown never shows the id", () =>
    expect(locationListLabel(["l1", { id: "l2" }, { id: "l3", name: "Roof" }], locations)).toBe(
      "Level 1 › Area A, Unknown location, Roof"
    ));
  it("passes names (already resolved by the server) through", () =>
    expect(locationListLabel(["Level 2"], locations)).toBe("Level 2"));
  it("empty stays empty", () => expect(locationListLabel([], locations)).toBe(""));
});

describe("formatLookupValue", () => {
  const lookups = { people: { U1: "Ann Lee" }, locations: { l1: "Level 1" } };
  it("dispatches by type (case-insensitive)", () => {
    expect(formatLookupValue("U1", "userId", lookups)).toBe("Ann Lee");
    expect(formatLookupValue([{ id: "U1", type: "user" }], "userList", lookups)).toBe("Ann Lee");
    expect(formatLookupValue(["a", "b"], "list", lookups)).toBe("a, b");
    expect(formatLookupValue(["l1"], "locationList", lookups)).toBe("Level 1");
  });
  it("returns undefined for other types", () =>
    expect(formatLookupValue("x", "string", lookups)).toBeUndefined());
  it("tolerates missing lookups", () =>
    expect(formatLookupValue("U1", "userid", undefined)).toBe("Unknown user"));
});
