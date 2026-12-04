// @vitest-environment jsdom
// Increment settings (the full page behind the Columns panel): its title, and "Back to RFIs"
// only while nothing is unsaved (then Cancel / Save instead).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import ConfigTab from "../ConfigTab.jsx";

afterEach(cleanup);

const configs = { "INC 3": { searchTerm: "embed", fields: [{ key: "status", label: "Status", enabled: true, order: 1, type: "string" }] } };

describe("ConfigTab (Increment settings)", () => {
  it("offers Back to RFIs until something changes, then Cancel", async () => {
    const api = { get: vi.fn(async () => configs), post: vi.fn() };
    render(
      <ConfigTab api={api} initialIncrement="INC 3" initialConfigs={configs} fieldSource={null} onSave={vi.fn()} onCancel={vi.fn()} />
    );
    await act(() => Promise.resolve());
    expect(screen.getByRole("heading", { name: "Increment settings" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Back to RFIs" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getByText(/Saves for/).textContent).toBe("Saves for INC 3 · everyone on the project");

    fireEvent.click(screen.getByRole("switch", { name: "Show Status" }));
    expect(screen.queryByRole("button", { name: "Back to RFIs" })).toBeNull();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
  });
});
