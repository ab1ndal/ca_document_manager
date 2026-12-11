import { describe, it, expect } from "vitest";
import { classifySaveError, openProblems, rowsWithEdits, settledProblems, unsavedText } from "../internalEditing.js";

describe("rowsWithEdits", () => {
  const rows = [{ id: "a", "nya:hot": "x" }, { id: "b" }];
  it("replaces only edited rows", () => {
    const out = rowsWithEdits(rows, { "a|nya:hot": { rfiId: "a", key: "nya:hot", value: "y", status: "failed" } });
    expect(out[0]).toMatchObject({ "nya:hot": "y", _editState: { "nya:hot": "failed" } });
    expect(out[1]).toBe(rows[1]);
    expect(rows[0]["nya:hot"]).toBe("x");
  });
  it("no edits: the same array", () => {
    expect(rowsWithEdits(rows, {})).toBe(rows);
  });
});

describe("classifySaveError", () => {
  const col = { name: "Hot" };
  const row = { customIdentifier: "05221" };
  it("goes by body.error, never by error class", () => {
    expect(classifySaveError({ status: 409, body: { error: "conflict", updatedBy: "Eleanor Siow" } }, col, row).kind).toBe("conflict");
    expect(classifySaveError({ status: 409, body: { error: "column_archived" } }, col, row).kind).toBe("archived");
    expect(classifySaveError({ status: 409, body: { error: "not_in_view" } }, col, row).kind).toBe("not_in_view");
    expect(classifySaveError({ status: 0 }, col, row)).toEqual({ kind: "failed", toast: "Couldn't save Hot for RFI 05221." });
  });
  it("an unknown file says so in plain words", () => {
    expect(classifySaveError({ status: 400, body: { error: "unknown_file" } }, { name: "SSK#" }, row)).toEqual({
      kind: "invalid",
      toast: "Couldn't save SSK# for RFI 05221: a file is not one of its files in ACC. Open the list again and pick from it.",
    });
  });
  it("conflict toast never says undefined", () => {
    expect(classifySaveError({ body: { error: "conflict" } }, col, row).toast).toBe("Someone changed Hot. Your text is kept: Review.");
  });
});

describe("words", () => {
  it("counts unsaved changes", () => {
    expect(unsavedText(1)).toBe("1 change not saved");
    expect(unsavedText(2)).toBe("2 changes not saved");
    expect(openProblems({ a: { status: "saving" }, b: { status: "failed" }, c: { status: "conflict" } })).toHaveLength(2);
  });
});

describe("settledProblems", () => {
  it("commits the editor, waits for in-flight saves, then reads the edits", async () => {
    let edits = { "a|k": { status: "saving" } };
    const order = [];
    const commit = () => order.push("commit");
    const wait = async () => {
      order.push("wait");
      await Promise.resolve();
      edits = { "a|k": { status: "failed" } };
    };
    const problems = await settledProblems(commit, wait, () => edits);
    expect(order).toEqual(["commit", "wait"]);
    expect(problems).toEqual([{ status: "failed" }]);
  });
  it("no problems once the saves settled cleanly", async () => {
    expect(await settledProblems(null, async () => {}, () => ({}))).toEqual([]);
  });
});

describe("a submittal revision row's save errors name the revision", () => {
  it("classifySaveError: Submittal 03 30 00-12 rev 1", async () => {
    const { classifySaveError: classify } = await import("../internalEditing.js");
    const row = { id: "s1~1", number: "03 30 00-12", revision: 1 };
    const out = classify({ status: 500, body: {} }, { name: "Engr" }, row, "submittal");
    expect(out.toast).toBe("Couldn't save Engr for Submittal 03 30 00-12 rev 1.");
    expect(out.toast).not.toContain("~");
    const archived = classify({ status: 409, body: { error: "column_archived" } }, { name: "Engr" }, row, "submittal");
    expect(archived.toast).toBe("This column was archived; your value for Submittal 03 30 00-12 rev 1 is kept.");
  });
});
