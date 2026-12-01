import { describe, it, expect } from "vitest";
import { AccDisconnectedError, ApiError, NotFoundError, TimeoutError } from "../api.js";
import { downloadErrorText, fetchRfiZip } from "../attachments.js";

describe("downloadErrorText", () => {
  it("names the problem and the recovery", () => {
    expect(downloadErrorText(new TimeoutError(1000), "05887")).toBe("Download of 05887 timed out — please try again.");
    expect(downloadErrorText(new AccDisconnectedError({}), "05887")).toBe("ACC is disconnected — downloads need an admin to reconnect.");
    expect(downloadErrorText(new NotFoundError({}), "05887")).toBe("Couldn't download 05887.");
    expect(downloadErrorText(new ApiError(502, {}), "")).toBe("Couldn't download this RFI's attachments.");
  });
});

describe("fetchRfiZip", () => {
  it("posts the folder to the project-scoped download-zip route with a long timeout", async () => {
    const calls = [];
    const api = { blob: async (path, opts) => { calls.push([path, opts]); return "BLOB"; } };
    expect(await fetchRfiZip(api, { storageUrn: "urn:f", customIdentifier: "05887" })).toBe("BLOB");
    expect(calls).toEqual([["/download-zip", { body: { storageUrn: "urn:f", customIdentifier: "05887" }, timeoutMs: 120000 }]]);
  });
});
