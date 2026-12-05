import { describe, it, expect } from "vitest";
import { AccDisconnectedError, ApiError, NotFoundError, TimeoutError } from "../api.js";
import {
  REFRESHED_TEXT,
  attachmentList,
  downloadErrorText,
  downloadFileOrRefresh,
  fetchRfiFile,
  fetchRfiZip,
  fileErrorText,
  fileMeta,
  formatBytes,
  isBusyError,
  listRfiFiles,
  responseFiles,
} from "../attachments.js";

const tooLarge = new ApiError(413, { error: "too_large", maxFiles: 50, maxMb: 500 });

describe("downloadErrorText", () => {
  it("names the problem and the recovery", () => {
    expect(downloadErrorText(new TimeoutError(1000), "05887")).toBe("Download of 05887 timed out — please try again.");
    expect(downloadErrorText(new AccDisconnectedError({}), "05887")).toBe("ACC is disconnected — downloads need an admin to reconnect.");
    expect(downloadErrorText(new NotFoundError({}), "05887")).toBe("Couldn't download 05887.");
    expect(downloadErrorText(new ApiError(502, {}), "")).toBe("Couldn't download this RFI's attachments.");
  });

  it("states the zip limits from the server", () => {
    expect(downloadErrorText(tooLarge, "05887")).toBe(
      "05887 has too many or too large files for one zip (limit 50 files, 500 MB). Download the files one at a time from the RFI's details.");
  });
});

describe("fileErrorText", () => {
  it("is neutral and names the file", () => {
    expect(fileErrorText(new NotFoundError({}), "A.pdf")).toBe("A.pdf is no longer in ACC. Reopen the RFI to see its current files.");
    expect(fileErrorText(new TimeoutError(1), "A.pdf")).toBe("Download of A.pdf timed out — please try again.");
    expect(fileErrorText(new AccDisconnectedError({}), "A.pdf")).toBe("ACC is disconnected — downloads need an admin to reconnect.");
    expect(fileErrorText(tooLarge, "A.pdf")).toBe("A.pdf is larger than 500 MB and can't be downloaded here. Open it in ACC.");
    expect(fileErrorText(new ApiError(502, { error: "acc_error", status: 500 }), "A.pdf")).toBe("Couldn't download A.pdf. Please try again.");
  });
});

describe("routes", () => {
  const recorder = () => {
    const calls = [];
    return {
      calls,
      blob: async (path, opts) => { calls.push(["blob", path, opts]); return "BLOB"; },
      get: async (path, opts) => { calls.push(["get", path, opts]); return { files: [] }; },
    };
  };

  it("zips every file of the RFI by id (no folder ids from the client)", async () => {
    const api = recorder();
    expect(await fetchRfiZip(api, { rfiId: "r/1" })).toBe("BLOB");
    expect(api.calls).toEqual([["blob", "/rfis/r%2F1/attachments/zip", { body: {}, timeoutMs: 220000 }]]);
  });

  it("downloads one file by its opaque ref", async () => {
    const api = recorder();
    await fetchRfiFile(api, { rfiId: "r1", ref: "abc" });
    expect(api.calls).toEqual([["blob", "/rfis/r1/attachments/file", { body: { ref: "abc" }, timeoutMs: 120000 }]]);
  });

  it("lists files with a short timeout and the caller's signal", async () => {
    const api = recorder();
    const signal = new AbortController().signal;
    expect(await listRfiFiles(api, "r1", { signal })).toEqual([]);
    expect(api.calls).toEqual([["get", "/rfis/r1/attachments", { timeoutMs: 15000, signal }]]);
  });
});

describe("attachmentList", () => {
  it("prefers live files, then stored names with refs", () => {
    const live = [{ name: "A.pdf", ref: "1", size: 10 }];
    expect(attachmentList({ attachments: [{ name: "B.pdf", ref: "2" }] }, live)).toBe(live);
    expect(attachmentList({ attachments: [{ name: "B.pdf", ref: "2" }] }, null)).toEqual([{ name: "B.pdf", ref: "2" }]);
    expect(attachmentList({ attachmentNames: ["C.pdf"] }, null)).toEqual([{ name: "C.pdf", ref: null }]);
    expect(attachmentList({}, null)).toEqual([]);
    expect(attachmentList(null, null)).toEqual([]);
  });
});

describe("formatBytes / fileMeta", () => {
  it("formats sizes readably", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(999)).toBe("999 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(12 * 1024 * 1024)).toBe("12 MB");
    expect(formatBytes(null)).toBe("");
    expect(formatBytes(-1)).toBe("");
  });

  it("joins what is known", () => {
    expect(fileMeta({ size: 2048, modifiedAt: null })).toBe("2 KB");
    expect(fileMeta({})).toBe("");
    expect(fileMeta({ size: 2048, modifiedAt: "2026-11-30T18:00:00Z" })).toMatch(/^2 KB · .+/);
  });
});

describe("downloadFileOrRefresh", () => {
  const api = (fileResult, listResult) => {
    const calls = [];
    return {
      calls,
      blob: async (path) => { calls.push(path); if (fileResult instanceof Error) throw fileResult; return fileResult; },
      get: async (path) => { calls.push(path); if (listResult instanceof Error) throw listResult; return listResult; },
    };
  };

  it("returns the blob when the file is there", async () => {
    const a = api("BLOB", { files: [] });
    expect(await downloadFileOrRefresh(a, { rfiId: "r1", ref: "x" })).toEqual({ blob: "BLOB" });
    expect(a.calls).toEqual(["/rfis/r1/attachments/file"]);
  });

  it("re-reads the folder when the synced name is stale", async () => {
    const files = [{ name: "New.pdf", ref: "n" }];
    const a = api(new NotFoundError({}), { files });
    expect(await downloadFileOrRefresh(a, { rfiId: "r1", ref: "x" })).toEqual({ refreshed: files });
    expect(a.calls).toEqual(["/rfis/r1/attachments/file", "/rfis/r1/attachments"]);
    expect(REFRESHED_TEXT).toBe("The file list was refreshed — try again.");
  });

  it("keeps other errors, and the original error when the re-read fails", async () => {
    const timeout = new TimeoutError(1);
    await expect(downloadFileOrRefresh(api(timeout, { files: [] }), { rfiId: "r1", ref: "x" })).rejects.toBe(timeout);
    const gone = new NotFoundError({});
    await expect(downloadFileOrRefresh(api(gone, new ApiError(502, {})), { rfiId: "r1", ref: "x" })).rejects.toBe(gone);
  });
});

describe("response files", () => {
  const detail = {
    attachments: [
      { name: "L2 HSS support.pdf", ref: "a", kind: null, responseId: null, addedAt: null },
      { name: "RFI-5369-NYA SSK.pdf", ref: "b", kind: "response", responseId: "resp-1", addedAt: "2026-11-20T18:00:00Z" },
      { name: "Other.pdf", ref: "c", kind: "response", responseId: "resp-2", addedAt: null },
    ],
  };

  it("lists the files attached to one response", () => {
    expect(responseFiles(detail, "resp-1").map((f) => f.name)).toEqual(["RFI-5369-NYA SSK.pdf"]);
    expect(responseFiles(detail, "nope")).toEqual([]);
    expect(responseFiles(detail, undefined)).toEqual([]);
    expect(responseFiles(null, "resp-1")).toEqual([]);
  });

  it("marks a response file in the attachment list", () => {
    expect(fileMeta(detail.attachments[1])).toMatch(/^From a response · .+/);
    expect(fileMeta(detail.attachments[2])).toBe("From a response");
    expect(fileMeta(detail.attachments[0])).toBe("");
    expect(fileMeta(detail.attachments[1], { origin: false })).toBe("");
  });
});

describe("busy downloads (503 busy)", () => {
  const busy = (retryAfter) => new ApiError(503, retryAfter === undefined ? { error: "busy" } : { error: "busy", retryAfter });

  it("says when to retry a zip", () => {
    expect(downloadErrorText(busy(20), "05221")).toBe("Downloads are busy right now. Try RFI 05221 again in about 20 seconds.");
    expect(downloadErrorText(busy(20), "")).toBe("Downloads are busy right now. Try this RFI's attachments again in about 20 seconds.");
  });

  it("says when to retry a file", () => {
    expect(fileErrorText(busy(12.4), "A.pdf")).toBe("Downloads are busy right now. Try A.pdf again in about 12 seconds.");
    expect(fileErrorText(busy(0.2), "A.pdf")).toBe("Downloads are busy right now. Try A.pdf again in about 1 seconds.".replace("1 seconds", "1 second"));
  });

  it("falls back to a minute without a number, a few minutes over 90 s", () => {
    expect(fileErrorText(busy(), "A.pdf")).toBe("Downloads are busy right now. Try A.pdf again in a minute.");
    expect(fileErrorText(busy("x"), "A.pdf")).toBe("Downloads are busy right now. Try A.pdf again in a minute.");
    expect(downloadErrorText(busy(120), "05221")).toBe("Downloads are busy right now. Try RFI 05221 again in a few minutes.");
  });

  it("a 503 that is not busy keeps the generic text", () => {
    expect(downloadErrorText(new ApiError(503, { error: "db_unavailable" }), "05221")).toBe("Couldn't download 05221.");
    expect(fileErrorText(new ApiError(503, null), "A.pdf")).toBe("Couldn't download A.pdf. Please try again.");
  });

  it("isBusyError is true only for 503 + busy", () => {
    expect(isBusyError(busy(5))).toBe(true);
    expect(isBusyError(new ApiError(503, {}))).toBe(false);
    expect(isBusyError(new ApiError(502, { error: "busy" }))).toBe(false);
    expect(isBusyError(new Error("x"))).toBe(false);
    expect(isBusyError(null)).toBe(false);
  });
});
