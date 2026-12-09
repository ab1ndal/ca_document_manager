import { describe, it, expect } from "vitest";
import { ApiError } from "../api.js";
import {
  DOWNLOAD_UNAVAILABLE_TEXT,
  fileCategoryWord,
  fileGroups,
  isDownloadUnavailable,
  revisionsNewestFirst,
  submittalDetailPath,
  submittalDetailRows,
  taskStatusWord,
} from "../submittalDetail.js";
import { downloadErrorText, fileErrorText } from "../attachments.js";

describe("submittal detail words", () => {
  it("file categories in words, neutral keys or the server's words; unknown -> Other files", () => {
    expect(fileCategoryWord("submission")).toBe("Submission");
    expect(fileCategoryWord("review_response")).toBe("Review response");
    expect(fileCategoryWord("previous_final_response")).toBe("Previous final response");
    expect(fileCategoryWord("Previous submission")).toBe("Previous submission");
    expect(fileCategoryWord("other")).toBe("Other files");
    expect(fileCategoryWord("Other")).toBe("Other files");
    expect(fileCategoryWord("weird_new_kind")).toBe("Other files");
    expect(fileCategoryWord(null)).toBe("Other files");
  });

  it("task statuses: Not started / In progress / Done / Other", () => {
    expect(taskStatusWord("not_started")).toBe("Not started");
    expect(taskStatusWord("In progress")).toBe("In progress");
    expect(taskStatusWord("completed")).toBe("Done");
    expect(taskStatusWord("Completed")).toBe("Done");
    expect(taskStatusWord("unknown")).toBe("Other");
    expect(taskStatusWord("")).toBe("Other");
  });

  it("the detail path encodes the id", () => {
    expect(submittalDetailPath("a/b")).toBe("/submittals/a%2Fb");
    expect(submittalDetailPath("s1~2", "v 1")).toBe("/submittals/s1~2?view=v%201");
  });
});

describe("revisions and files", () => {
  it("revisions newest first; a revision without a number last", () => {
    const out = revisionsNewestFirst([{ number: 0 }, { number: 2 }, { number: null }, { number: 1 }]);
    expect(out.map((r) => r.number)).toEqual([2, 1, 0, null]);
    expect(revisionsNewestFirst(null)).toEqual([]);
  });

  it("files grouped by revision (newest first), then category in the word map's order", () => {
    const files = [
      { ref: "a", name: "old.pdf", category: "Previous submission", revision: 0 },
      { ref: "b", name: "markup.pdf", category: "Review response", revision: 1 },
      { ref: "c", name: "sub.pdf", category: "Submission", revision: 1 },
      { ref: "d", name: "sub2.pdf", category: "submission", revision: 1 },
      { ref: "e", name: "misc.pdf", category: null, revision: null },
    ];
    const groups = fileGroups(files);
    expect(groups.map((g) => g.label)).toEqual([
      "Submission · rev 1",
      "Review response · rev 1",
      "Previous submission · rev 0",
      "Other files",
    ]);
    expect(groups.every((g) => g.thisRow === false)).toBe(true);
    // the files of the revision the panel was opened on mark their group "This row"
    const focused = fileGroups(files.map((f) => ({ ...f, thisRevision: f.revision === 0 })));
    expect(focused.filter((g) => g.thisRow).map((g) => g.label)).toEqual(["Previous submission · rev 0"]);
    expect(groups[0].files.map((f) => f.name)).toEqual(["sub.pdf", "sub2.pdf"]);
    expect(fileGroups(null)).toEqual([]);
  });

  it("details: spec, package, type, people and dates; empty ones left out", () => {
    const rows = submittalDetailRows({
      specSection: "033100", specTitle: "Structural concrete", package: "P-1", type: "Shop drawings",
      manager: "Raj Patel", subcontractor: "", priority: "High", dueDate: "2026-12-20",
    }, { statusLabel: "Open - In review" });
    const byLabel = Object.fromEntries(rows.map((r) => [r.label, r.value]));
    expect(byLabel["Spec section"]).toBe("033100 · Structural concrete");
    expect(byLabel.Package).toBe("P-1");
    expect(byLabel.Type).toBe("Shop drawings");
    expect(byLabel.Manager).toBe("Raj Patel");
    expect(byLabel.Priority).toBe("High");
    expect(byLabel["Submittal due date"]).toBe("12/20/2026");
    expect(byLabel["Source status"]).toBe("Open - In review");
    expect("Subcontractor" in byLabel).toBe(false);
  });
});

describe("refused downloads (409 download_unavailable)", () => {
  const refused = new ApiError(409, { error: "download_unavailable" });
  it("are told in words, in the zip and the per-file messages", () => {
    expect(isDownloadUnavailable(refused)).toBe(true);
    expect(isDownloadUnavailable(new ApiError(409, { error: "other" }))).toBe(false);
    expect(DOWNLOAD_UNAVAILABLE_TEXT).toBe("ACC didn't allow the download; the file names are listed so you can open them in ACC.");
    expect(downloadErrorText(refused, "033100-01")).toBe(DOWNLOAD_UNAVAILABLE_TEXT);
    expect(fileErrorText(refused, "a.pdf")).toBe(DOWNLOAD_UNAVAILABLE_TEXT);
  });
});

describe("revision rows", () => {
  const rows = [
    { id: "k0", revision: 0, listed: true },
    { id: "k1", revision: 1, listed: false },
    { id: "k2", revision: 2, listed: true },
    { id: "k3", revision: 3, listed: true },
  ];

  it("the previous listed revision is the highest listed one below the focus, not always r-1", async () => {
    const { previousListedRevision } = await import("../submittalDetail.js");
    expect(previousListedRevision(rows, 3)).toEqual(rows[2]);
    expect(previousListedRevision(rows, 2)).toEqual(rows[0]);
    expect(previousListedRevision(rows, 0)).toBeNull();
    expect(previousListedRevision(null, 2)).toBeNull();
    expect(previousListedRevision(rows, null)).toBeNull();
  });

  it("finds a revision's row", async () => {
    const { revisionRowOf } = await import("../submittalDetail.js");
    expect(revisionRowOf(rows, 1)).toEqual(rows[1]);
    expect(revisionRowOf(rows, 9)).toBeNull();
  });
});
