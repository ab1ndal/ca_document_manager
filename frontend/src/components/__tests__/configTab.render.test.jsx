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

const UUID = "0b5a2c1e-1111-2222-3333-444455556666";
const hiddenSource = {
  catalog: {
    projectId: "p",
    version: 1,
    fields: [
      { key: "status", name: "Status", origin: "builtin", category: "workflow" },
      { key: UUID, name: "Discipline", origin: "custom", hidden: true, category: "customAttributes" },
    ],
  },
};
const withHidden = {
  "INC 3": {
    searchTerm: "embed",
    fields: [
      { key: "status", label: "Status", enabled: true, order: 1, type: "string" },
      { key: UUID, label: "Discipline", enabled: true, order: 2, type: "string" },
    ],
  },
};

describe("ConfigTab Open Fields", () => {
  function renderTab() {
    const api = { get: vi.fn(async () => withHidden), post: vi.fn() };
    const onOpenSetupFields = vi.fn();
    render(
      <ConfigTab
        api={api}
        initialIncrement="INC 3"
        initialConfigs={withHidden}
        fieldSource={hiddenSource}
        onSave={vi.fn()}
        onCancel={vi.fn()}
        onOpenSetupFields={onOpenSetupFields}
      />
    );
    return { onOpenSetupFields };
  }

  it("goes straight to setup when nothing is unsaved", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const { onOpenSetupFields } = renderTab();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onOpenSetupFields).toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("asks before dropping unsaved changes, and stays when the user says no", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { onOpenSetupFields } = renderTab();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("switch", { name: "Show Status" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/unsaved changes to INC 3/));
    expect(onOpenSetupFields).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(onOpenSetupFields).toHaveBeenCalled();
    confirm.mockRestore();
  });
});
