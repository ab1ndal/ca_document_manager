// Submittal sync words for the admin portal (submittals plan, Task 7): the overview line and
// the Clear back-off request per kind. Never a code or an id.
import { describe, it, expect, vi } from "vitest";
import { clearBackoff, describeKindSync, KIND_SYNC_NAMES } from "../admin.js";
import { describeSyncError } from "../setup.js";
import { describeRefresh } from "../syncStatus.js";

const at = "2026-12-05T17:50:00+00:00";

describe("describeKindSync", () => {
  it("words each state, most urgent first", () => {
    expect(describeKindSync({ coordinator: { running: true } }).label).toBe("Syncing now");
    expect(describeKindSync({ coordinator: { firstReadRunning: true } }).label)
      .toBe("First full read running");
    const paused = describeKindSync({ scheduler: { failures: 2, skipTicks: 1, result: "backoff" } }, { everySeconds: 600 });
    expect(paused.label).toMatch(/^Paused after 2 failed syncs/);
    expect(paused.tone).toBe("amber");
    const failed = describeKindSync({ health: { lastError: "submittals_forbidden" } });
    expect(failed.tone).toBe("red");
    expect(failed.label).toMatch(/submittals/i);
    expect(describeKindSync({ health: {} }).label).toBe("Not synced yet");
    expect(describeKindSync({ health: { lastIncrementalSuccessAt: at } }).label).toMatch(/^Synced /);
    expect(describeKindSync(null).label).toBe("Not synced yet");
  });

  it("never shows raw error text or codes", () => {
    const d = describeKindSync({ health: { lastError: "GET https://acc/x 500 body" } });
    expect(d.label).not.toMatch(/https|500|_/);
    expect(KIND_SYNC_NAMES.submittal).toBe("Submittals");
  });
});

describe("submittal error words", () => {
  it("knows the submittal sync codes", () => {
    for (const code of ["submittals_unavailable", "submittals_forbidden", "detail_failing", "identity_mismatch"]) {
      expect(describeSyncError(code)).not.toBe(describeSyncError("sync_failed"));
      expect(describeSyncError(code)).not.toContain("_");
      expect(describeRefresh({ error: code })).not.toMatch(/ACC check failed/);
    }
  });
});

describe("clearBackoff", () => {
  it("adds ?kind= only for another kind than RFIs", () => {
    const api = { post: vi.fn(() => Promise.resolve({})) };
    clearBackoff(api, "p 1");
    clearBackoff(api, "p 1", "submittal");
    expect(api.post.mock.calls.map((c) => c[0])).toEqual([
      "/api/admin/projects/p%201/backoff/clear",
      "/api/admin/projects/p%201/backoff/clear?kind=submittal",
    ]);
  });
});
