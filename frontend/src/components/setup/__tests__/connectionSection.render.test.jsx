// @vitest-environment jsdom
// ACC connection panel: the app id the owner's ACC admin must allow (with Copy), and a
// "Sync problems" row that never reads "None".
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ConnectionSection from "../ConnectionSection.jsx";

const CID = "aBcD1234clientid";
const base = { connected: true, accountName: "NYA", accountEmail: null, connectedAt: null,
  connectedBy: null, lastSyncAt: "2026-12-01T10:00:00Z", lastError: null, apsClientId: CID };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(conn, props = {}) {
  const onToast = vi.fn();
  const api = { get: vi.fn().mockResolvedValue(conn), post: vi.fn() };
  render(<ConnectionSection api={api} project={{ status: "active", platformProject: { name: "P" } }}
    canConnect onChanged={vi.fn()} onToast={onToast} {...props} />);
  return onToast;
}

function stubClipboard(writeText) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}

describe("ConnectionSection", () => {
  it("shows the client id with a Copy button", async () => {
    show(base);
    expect(await screen.findByText("App to allow in ACC")).toBeTruthy();
    expect(screen.getByDisplayValue(CID).readOnly).toBe(true);
    expect(screen.getByRole("button", { name: /copy/i })).toBeTruthy();
    expect(screen.getByText(/Account Admin → Custom Integrations/)).toBeTruthy();
  });

  it("Copy writes the id to the clipboard and says so", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    stubClipboard(writeText);
    const onToast = show(base);
    fireEvent.click(await screen.findByRole("button", { name: /copy/i }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Client id copied.", "success"));
    expect(writeText).toHaveBeenCalledWith(CID);
    expect(screen.getByRole("button", { name: /copied/i })).toBeTruthy();
  });

  it("Copy failure selects the text and says how to copy", async () => {
    stubClipboard(vi.fn().mockRejectedValue(new Error("denied")));
    const onToast = show(base);
    fireEvent.click(await screen.findByRole("button", { name: /copy/i }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith(
      "Couldn't copy — the client id is selected, press Ctrl+C.", "error"));
    const field = screen.getByDisplayValue(CID);
    expect(document.activeElement).toBe(field);
    expect([field.selectionStart, field.selectionEnd]).toEqual([0, CID.length]);
  });

  it("no client id from an older server hides the row", async () => {
    show({ ...base, apsClientId: undefined });
    await screen.findByText("Status");
    expect(screen.queryByText("App to allow in ACC")).toBeNull();
    expect(screen.queryByRole("button", { name: /copy/i })).toBeNull();
  });

  it("the not-connected reminder carries the id too", async () => {
    show({ ...base, connected: false, lastSyncAt: null });
    expect(await screen.findByText(/ask the owner's ACC account admin/)).toBeTruthy();
    expect(screen.getAllByDisplayValue(CID).length).toBe(2);
  });

  it('Sync problems reads "No problems in the latest syncs" after a sync', async () => {
    show(base);
    expect(await screen.findByText("Sync problems")).toBeTruthy();
    expect(screen.getByText("No problems in the latest syncs")).toBeTruthy();
    expect(screen.queryByText("Last error")).toBeNull();
  });

  it('... "Waiting for the first sync" before any', async () => {
    show({ ...base, lastSyncAt: null });
    expect(await screen.findByText("Waiting for the first sync")).toBeTruthy();
  });

  it("an error shows the described error, never the word None", async () => {
    show({ ...base, lastError: "sync_failed" });
    await screen.findByText("Sync problems");
    expect(screen.queryByText("None")).toBeNull();
    expect(screen.queryByText("No problems in the latest syncs")).toBeNull();
    expect(screen.getByText("The last sync didn't finish. It will try again.")).toBeTruthy();
  });
});
