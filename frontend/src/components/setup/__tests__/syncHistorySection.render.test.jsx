// @vitest-environment jsdom
// Setup "Sync history": the project's syncs in plain words, a failure says why in the app's
// words (never ACC's raw text), "Show more" pages by the cursor.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import SyncHistorySection from "../SyncHistorySection.jsx";
import { runResult, runRow } from "@/lib/syncHistory";

afterEach(cleanup);

const run = (id, extra = {}) => ({
  id, kind: "incremental", trigger: "scheduled", status: "ok", startedAt: "2026-12-04T18:00:00Z",
  finishedAt: "2026-12-04T18:00:05Z", durationMs: 5000, changed: 3, warningCount: 0, stopped: false, error: null, ...extra,
});

describe("sync history words", () => {
  it("names kinds, triggers and results; a raw error never shows", () => {
    expect(runRow(run(1))).toMatchObject({ kind: "Changes only", trigger: "Scheduled", result: "Done", failed: false, why: null, changed: 3 });
    const raw = runRow(run(2, { status: "error", error: "ACC 500 at https://developer.api.autodesk.com/x" }));
    expect(raw.result).toBe("Failed");
    expect(raw.why).toBe("The last sync didn't finish. It will try again.");
    expect(runRow(run(3, { status: "error", error: "acc_disconnected" })).why).toMatch(/connection has expired/);
    expect(runResult(run(4, { stopped: true, status: "running" }))).toBe("Stopped (the app restarted)");
    expect(runResult(run(5, { status: "interrupted" }))).toBe("Stopped (the app restarted)");
    expect(runRow(run(5, { status: "interrupted" })).failed).toBe(false); // neutral, not red
    expect(runRow(run(5, { kind: "full", trigger: "manual" }))).toMatchObject({ kind: "Full", trigger: "Sync now" });
  });
});

describe("SyncHistorySection", () => {
  it("lists the runs and loads more by the cursor", async () => {
    const api = {
      get: vi.fn()
        .mockResolvedValueOnce({ runs: [run(9), run(8, { status: "error", error: "sync_failed" })], next: 8 })
        .mockResolvedValueOnce({ runs: [run(7)], next: null }),
    };
    render(<SyncHistorySection api={api} />);
    expect(await screen.findByText("Failed")).toBeTruthy();
    expect(api.get.mock.calls[0][0]).toBe("/sync-runs?limit=10");
    expect(screen.getByRole("heading", { name: "Sync history" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    await waitFor(() => expect(screen.getAllByRole("row")).toHaveLength(4)); // header + 3
    expect(api.get.mock.calls[1][0]).toBe("/sync-runs?limit=10&before=8");
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("says when there are no syncs, and offers a retry on failure", async () => {
    const api = { get: vi.fn().mockRejectedValueOnce(new Error("down")).mockResolvedValueOnce({ runs: [], next: null }) };
    render(<SyncHistorySection api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/No syncs yet/)).toBeTruthy();
  });
});
