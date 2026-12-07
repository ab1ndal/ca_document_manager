import { describe, it, expect } from "vitest";
import { ApiError, AuthError, NotFoundError, TimeoutError } from "../api.js";
import {
  directPick,
  findErrorText,
  findPath,
  noMatchText,
  readRfiParam,
  searchWithRfi,
  stepActive,
} from "../findRfi.js";

const A = { id: "a", number: "02027", title: "Door hardware", status: "Closed", match: "exact" };
const B = { id: "b", number: "02027.1", title: "Door hardware rev", status: "Open", match: "suffix" };

describe("findPath", () => {
  it("trims and encodes the typed number", () => {
    expect(findPath(" 02027 ")).toBe("/rfis/find?number=02027");
    expect(findPath("A/1 2")).toBe("/rfis/find?number=A%2F1%202");
  });
});

describe("directPick", () => {
  it("opens only a single match; several -> the list", () => {
    expect(directPick([A])).toBe(A);
    expect(directPick([A, B])).toBeNull();
    expect(directPick([])).toBeNull();
    expect(directPick(undefined)).toBeNull();
  });
});

describe("stepActive", () => {
  it("moves within the list and wraps", () => {
    expect(stepActive(-1, 1, 3)).toBe(0);
    expect(stepActive(0, 1, 3)).toBe(1);
    expect(stepActive(2, 1, 3)).toBe(0);
    expect(stepActive(0, -1, 3)).toBe(2);
    expect(stepActive(-1, -1, 3)).toBe(2);
    expect(stepActive(0, 1, 0)).toBe(-1);
  });
});

describe("messages", () => {
  it("says plainly when nothing has the number", () => {
    expect(noMatchText(" 2027 ")).toBe("No RFI numbered “2027”.");
  });
  it("words errors without codes (the app's shared error words)", () => {
    expect(findErrorText(new ApiError(400, { error: "bad_number" }))).toBe(
      "Type an RFI number, e.g. 02027."
    );
    expect(findErrorText(new AuthError(null))).toBe("Your sign-in has expired — please sign in again.");
    expect(findErrorText(new TimeoutError(8000))).toBe("The server is taking too long to answer.");
    expect(findErrorText(new ApiError(0, null))).toBe("Can't reach the server.");
    expect(findErrorText(new NotFoundError(null))).toBe("This project is no longer available.");
    expect(findErrorText(new ApiError(503, null))).toBe("The database is unavailable right now.");
    expect(findErrorText(new ApiError(500, null))).toBe("Couldn't search right now — try again.");
  });
});

describe("?rfi= deep link", () => {
  it("reads the number", () => {
    expect(readRfiParam("?project=p&rfi=02027")).toBe("02027");
    expect(readRfiParam("?rfi=%20%20")).toBe("");
    expect(readRfiParam("")).toBe("");
  });
  it("sets and clears it, keeping other params", () => {
    expect(searchWithRfi("?project=p", "02027")).toBe("?project=p&rfi=02027");
    expect(searchWithRfi("?project=p&rfi=1", "")).toBe("?project=p");
    expect(searchWithRfi("?rfi=1", null)).toBe("");
  });
});

describe("the submittal link and Find carry a revision", () => {
  it("?submittal=&rev= round-trips; RFIs never get a rev", async () => {
    const { readItemParam, searchWithItem, findQuery, resultStatus } = await import("../findItem.js");
    const search = searchWithItem("?project=p", "03 30 00-12", "submittal", 2);
    expect(new URLSearchParams(search).get("submittal")).toBe("03 30 00-12");
    expect(new URLSearchParams(search).get("rev")).toBe("2");
    expect(readItemParam(search, "submittal")).toBe("03 30 00-12 rev 2");
    expect(findQuery(readItemParam(search, "submittal"), "submittal")).toEqual({ number: "03 30 00-12", revision: 2 });
    // clearing the number clears the rev
    expect(searchWithItem(search, "", "submittal")).toBe("?project=p");
    // a bad rev is ignored
    expect(readItemParam("?submittal=033100-01&rev=x", "submittal")).toBe("033100-01");
    // RFIs: unchanged
    expect(searchWithItem("", "05887", "rfi", 3)).toBe("?rfi=05887");
    expect(readItemParam("?rfi=05887&rev=2", "rfi")).toBe("05887");
    expect(findQuery("05887 rev 2", "rfi")).toEqual({ number: "05887 rev 2", revision: null });
    expect(resultStatus({ state: "superseded" })).toBe("Superseded");
  });
});
