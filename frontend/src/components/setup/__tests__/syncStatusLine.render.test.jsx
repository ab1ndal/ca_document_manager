// @vitest-environment jsdom
// Setup's "Sync" status (replaces "Sync history"): one line per enabled kind, a Note in words
// only when something needs doing ("since" from the kind's runs, always asked with ?kind=), and
// the "See recent syncs" link for Admins only.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import SyncStatusLine from "../SyncStatusLine.jsx";

afterEach(cleanup);

const recent = () => new Date(Date.now() - 3 * 60_000).toISOString();
const ok = () => ({ lastIncrementalSuccessAt: recent(), lastFullSuccessAt: recent(), stale: false, running: false });

function show(project, props = {}) {
  const api = { get: vi.fn().mockResolvedValue({ runs: [] }) };
  render(<SyncStatusLine api={api} project={{ status: "active", connection: { connected: true }, ...project }} {...props} />);
  return api;
}

describe("SyncStatusLine", () => {
  it("up to date: one line, no Note, no runs read, no link", () => {
    const api = show({ itemKinds: ["rfi"], sync: ok() }, { canSeeRuns: true, onOpenRecentSyncs: vi.fn() });
    expect(screen.getByRole("heading", { name: "Sync" })).toBeTruthy();
    expect(screen.getByText(/^Up to date: last checked 3 min ago/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "See recent syncs" })).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it("both kinds: a line each, named; a kind that is off has none", () => {
    show({ itemKinds: ["rfi", "submittal"], sync: ok(), kinds: { submittal: { ...ok(), running: true } } });
    expect(screen.getByText("RFIs")).toBeTruthy();
    expect(screen.getByText("Submittals")).toBeTruthy();
    expect(screen.getByText("Syncing now…")).toBeTruthy();
    cleanup();
    show({ itemKinds: ["submittal"], sync: { lastError: "sync_failed" }, kinds: { submittal: ok() } });
    expect(screen.queryByText("RFIs")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("failing: says since when and why in words, reads the kind's runs with ?kind=, Admins get the link", async () => {
    const onOpen = vi.fn();
    const failedAt = new Date(Date.now() - 50 * 60_000).toISOString();
    const api = { get: vi.fn().mockResolvedValue({ runs: [
      { id: 3, status: "error", startedAt: new Date(Date.now() - 10 * 60_000).toISOString() },
      { id: 2, status: "error", startedAt: failedAt },
      { id: 1, status: "ok", startedAt: new Date(Date.now() - 60 * 60_000).toISOString() },
    ] }) };
    render(<SyncStatusLine api={api}
      project={{ status: "active", itemKinds: ["submittal"], kinds: { submittal: { ...ok(), lastError: "acc_disconnected", stale: true } } }}
      canSeeRuns onOpenRecentSyncs={onOpen} />);
    const note = await screen.findByText(/^Failing since .* PT\. The ACC connection has expired/);
    expect(note).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/sync-runs?kind=submittal&limit=20", expect.any(Object));
    expect(screen.queryByText(/acc_disconnected/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "See recent syncs" }));
    expect(onOpen).toHaveBeenCalled();
  });

  it("failing without the runs right: the reason only, no runs read, no link", () => {
    const api = show({ itemKinds: ["rfi"], sync: { ...ok(), lastError: "sync_failed" } });
    expect(screen.getByRole("alert").textContent).toBe("The last sync didn't finish. It will try again.");
    expect(api.get).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "See recent syncs" })).toBeNull();
  });
});
