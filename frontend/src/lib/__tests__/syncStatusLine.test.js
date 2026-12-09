// Setup's sync status line (setup flow Task 9, replaces "Sync history"): one line per enabled
// kind in words, the stale rule as the server's, and "failing since" from the recent runs.
import { describe, it, expect, vi } from "vitest";
import {
  FAILING_RUNS_LIMIT,
  ago,
  failingSince,
  failingText,
  fetchKindRuns,
  incrementalBehind,
  kindStatuses,
  statusLine,
} from "../syncStatus.js";

// 10:00 AM PST on Dec 8 (inside the 06-20 PT sync hours) and 10:00 PM PST (outside)
const DAY = new Date("2026-12-08T18:00:00Z");
const NIGHT = new Date("2026-12-09T06:00:00Z");
const min = (n, from = DAY) => new Date(from.getTime() - n * 60_000).toISOString();

describe("statusLine", () => {
  it("up to date: the quick check's age and the nightly full check's Pacific time", () => {
    const s = statusLine({ lastIncrementalSuccessAt: min(6), lastFullSuccessAt: "2026-12-08T10:14:00Z", stale: false }, { now: DAY });
    expect(s).toMatchObject({ state: "ok", tone: "emerald", actionable: false });
    expect(s.text).toBe("Up to date: last checked 6 min ago; nightly full check done 2:14 AM PT.");
  });

  it("a full check on another day names its date", () => {
    const s = statusLine({ lastIncrementalSuccessAt: min(1), lastFullSuccessAt: "2026-12-07T10:14:00Z", stale: false }, { now: DAY });
    expect(s.text).toBe("Up to date: last checked 1 min ago; nightly full check done 12/07/2026 2:14 AM PT.");
  });

  it("running, never synced, unknown", () => {
    expect(statusLine({ running: true, lastError: "sync_failed" }, { now: DAY })).toMatchObject({ state: "running", text: "Syncing now…" });
    expect(statusLine({ stale: true }, { now: DAY })).toMatchObject({ state: "never", actionable: false });
    expect(statusLine(null, { now: DAY })).toMatchObject({ state: "unknown", actionable: false });
  });

  it("failing: actionable, the reason in the app's words, never the code or raw text", () => {
    const s = statusLine({ lastIncrementalSuccessAt: min(90), lastError: "acc_disconnected", stale: true }, { now: DAY });
    expect(s).toMatchObject({ state: "failing", tone: "rose", actionable: true });
    expect(s.text).toBe("Sync failing: last checked 1 h ago.");
    expect(s.reason).toBe("The ACC connection has expired — reconnect to resume syncing.");
    const raw = statusLine({ lastError: "HTTP 500 https://developer.api.autodesk.com/x" }, { now: DAY });
    expect(raw.reason).toBe("The last sync didn't finish. It will try again.");
    expect(raw.text).toBe("Sync failing: not synced yet.");
  });

  it("disconnected wins and says what to do", () => {
    const s = statusLine({ lastIncrementalSuccessAt: min(6), stale: false }, { now: DAY, connected: false });
    expect(s).toMatchObject({ state: "disconnected", actionable: true, reason: "Reconnect ACC to resume syncing." });
  });

  it("behind inside the sync hours: the age; outside them: since when", () => {
    const full = min(60 * 8);
    const day = statusLine({ lastIncrementalSuccessAt: min(120), lastFullSuccessAt: full, stale: true }, { now: DAY });
    expect(day).toMatchObject({ state: "behind", tone: "amber", actionable: false });
    expect(day.text).toBe("Behind: last checked 2 h ago. Checks run every 10 minutes, 6:00 AM to 8:00 PM PT.");
    // the last check at 3:00 PM PT, the window closed at 8:00 PM: behind
    const night = statusLine({ lastIncrementalSuccessAt: "2026-12-08T23:00:00Z", lastFullSuccessAt: full, stale: true }, { now: NIGHT });
    expect(night.text).toBe("Behind: no check since 3:00 PM PT. Checks run every 10 minutes, 6:00 AM to 8:00 PM PT.");
  });

  it("only the nightly full check overdue", () => {
    const s = statusLine({ lastIncrementalSuccessAt: min(5), lastFullSuccessAt: "2026-12-06T10:00:00Z", stale: true }, { now: DAY });
    expect(s.state).toBe("full_overdue");
    expect(s.text).toBe("Behind on the nightly full check: last checked 5 min ago; the last full check finished 12/06/2026 2:00 AM PT.");
  });
});

describe("incrementalBehind", () => {
  it("mirrors store.incremental_stale: 30 min inside the hours, measured from the close outside", () => {
    expect(incrementalBehind(min(29), DAY)).toEqual({ behind: false, inHours: true });
    expect(incrementalBehind(min(31), DAY)).toEqual({ behind: true, inHours: true });
    // 7:50 PM PT last check, now 10 PM PT: within 30 min of the 8 PM close, a quiet night
    expect(incrementalBehind("2026-12-09T03:50:00Z", NIGHT)).toEqual({ behind: false, inHours: false });
    expect(incrementalBehind("2026-12-09T03:20:00Z", NIGHT)).toEqual({ behind: true, inHours: false });
    expect(incrementalBehind(null, DAY).behind).toBe(true);
  });
});

describe("kindStatuses", () => {
  const ok = { lastIncrementalSuccessAt: min(3), lastFullSuccessAt: min(400), stale: false };
  it("one line per enabled kind; a kind that is off says nothing", () => {
    const both = kindStatuses({ itemKinds: ["rfi", "submittal"], sync: ok, kinds: { submittal: ok } }, DAY);
    expect(both.map((l) => [l.kind, l.status.state])).toEqual([["rfi", "ok"], ["submittal", "ok"]]);
    const subOnly = kindStatuses({ itemKinds: ["submittal"], sync: { lastError: "sync_failed" }, kinds: { submittal: ok } }, DAY);
    expect(subOnly.map((l) => [l.kind, l.status.state])).toEqual([["submittal", "ok"]]);
  });

  it("ACC disconnected counts only for a kind that synced before", () => {
    const lines = kindStatuses({ itemKinds: ["rfi", "submittal"], connection: { connected: false }, sync: ok, kinds: { submittal: {} } }, DAY);
    expect(lines.map((l) => l.status.state)).toEqual(["disconnected", "never"]);
  });
});

describe("failingSince", () => {
  const run = (id, status, startedAt, extra = {}) => ({ id, status, startedAt, ...extra });
  it("the oldest failure after the newest finished run", () => {
    const runs = [
      run(5, "running", "2026-12-08T17:50:00Z"),
      run(4, "error", "2026-12-08T17:40:00Z"),
      run(3, "interrupted", "2026-12-08T17:30:00Z"),
      run(2, "error", "2026-12-08T16:10:00Z"),
      run(1, "ok", "2026-12-08T16:00:00Z"),
    ];
    const f = failingSince(runs);
    expect(f).toEqual({ since: "2026-12-08T16:10:00Z", count: 2, more: false });
    expect(failingText(f, DAY)).toBe("Failing since 8:10 AM PT.");
  });

  it("no finished run on a full page: fails for longer; the newest finished one ok: nothing", () => {
    const full = Array.from({ length: FAILING_RUNS_LIMIT }, (_, i) => run(100 - i, "error", `2026-12-08T17:${String(59 - i).padStart(2, "0")}:00Z`));
    const f = failingSince(full);
    expect(f).toMatchObject({ count: FAILING_RUNS_LIMIT, more: true });
    expect(failingText(f, DAY)).toBe(`Failing for the last ${FAILING_RUNS_LIMIT} syncs or more.`);
    // a shorter page is the whole history: "since" its oldest failure, never "or more"
    const short = failingSince([run(2, "error", "2026-12-08T17:40:00Z"), run(1, "error", "2026-12-08T17:30:00Z")]);
    expect(short).toEqual({ since: "2026-12-08T17:30:00Z", count: 2, more: false });
    expect(failingText(short, DAY)).toBe("Failing since 9:30 AM PT.");
    expect(failingSince([run(2, "warning", "x"), run(1, "error", "y")])).toBeNull();
    expect(failingSince([])).toBeNull();
    expect(failingText(null)).toBeNull();
  });

  it("asks the runs of one kind, always with ?kind=", () => {
    const api = { get: vi.fn().mockResolvedValue({ runs: [] }) };
    fetchKindRuns(api, "submittal", { timeoutMs: 5 });
    expect(api.get).toHaveBeenCalledWith("/sync-runs?kind=submittal&limit=20", { timeoutMs: 5 });
  });
});

describe("ago", () => {
  it("minutes, hours, days", () => {
    expect(ago(min(0), DAY)).toBe("just now");
    expect(ago(min(60 * 24), DAY)).toBe("1 day ago");
    expect(ago(min(60 * 50), DAY)).toBe("2 days ago");
  });
});
