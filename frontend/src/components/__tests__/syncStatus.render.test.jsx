// @vitest-environment jsdom
// SyncStatus in the compact title row: Sync now stays a button; Full sync moved behind "⋯".
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import SyncStatus from "../SyncStatus.jsx";

afterEach(cleanup);

const props = (over = {}) => ({
  sync: { lastIncrementalSuccessAt: "2026-12-10T23:39:00Z" },
  refreshInfo: { checking: false, result: null },
  onSyncNow: vi.fn(async () => {}),
  ...over,
});

describe("SyncStatus (compact)", () => {
  it("Sync now runs an incremental sync; Full sync is in the more menu and asks first", async () => {
    const p = props({ canFullSync: true });
    render(<SyncStatus {...p} />);
    fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
    expect(p.onSyncNow).toHaveBeenCalledWith("incremental");
    expect(screen.queryByRole("button", { name: /Full sync/ })).toBeNull();
    fireEvent.keyDown(screen.getByRole("button", { name: "More sync actions" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Full sync…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Run a full sync?")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Start full sync" }));
    expect(p.onSyncNow).toHaveBeenCalledWith("full");
  });

  it("without Full sync rights there is no more menu", () => {
    render(<SyncStatus {...props()} />);
    expect(screen.getByRole("button", { name: "Sync now" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "More sync actions" })).toBeNull();
  });
});
