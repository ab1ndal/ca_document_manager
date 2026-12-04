import { describe, it, expect, vi } from "vitest";
import { describeRefresh, describeSynced } from "../syncStatus.js";

describe("syncStatus", () => {
  it("maps known refresh errors; an unknown code shows generic text, never the code", () => {
    expect(describeRefresh({ done: true, changed: 0, error: "full_sync_required" })).toMatch(/full sync/);
    expect(describeRefresh({ done: true, changed: 0, error: "acc_disconnected" })).toMatch(/disconnected/);
    expect(describeRefresh({ done: true, changed: 0, error: "db_unavailable" })).toMatch(/Database/);
    expect(describeRefresh({ done: true, changed: 0, error: "fenced" })).toMatch(/superseded/);
    expect(describeRefresh({ done: true, changed: 0, error: "platform_project_changed" })).toBe(
      "ACC project changed \u2014 refresh again shortly" // escaped: catches a mis-encoded dash
    );
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(describeRefresh({ done: true, changed: 0, error: "429 Too Many" })).toBe("ACC check failed — it will try again");
    expect(warn).toHaveBeenCalledWith(expect.any(String), "429 Too Many");
    warn.mockRestore();
    const failed = describeRefresh({ done: true, changed: 0, error: "sync_failed" });
    expect(failed).toMatch(/didn't finish/);
    expect(failed).not.toMatch(/sync_failed/);
  });

  it("cap hit is reported, success is silent", () => {
    expect(describeRefresh({ done: false, changed: 0, syncedAt: null })).toMatch(/still running/);
    expect(describeRefresh({ done: true, changed: 3, syncedAt: "2026-03-01T20:00:00Z" })).toBeNull();
    expect(describeRefresh(null)).toBeNull();
  });

  it("synced time is Pacific, refresh result wins over view health", () => {
    expect(describeSynced({ lastIncrementalSuccessAt: "2026-03-01T20:00:00Z" }, null)).toBe(
      "Synced with ACC 03/01/2026 12:00 PM PT"
    );
    expect(describeSynced({ lastIncrementalSuccessAt: "2026-03-01T20:00:00Z" }, { syncedAt: "2026-03-01T21:00:00Z" })).toBe(
      "Synced with ACC 03/01/2026 1:00 PM PT"
    );
    expect(describeSynced(null, null)).toBe("Not synced yet");
  });
});
