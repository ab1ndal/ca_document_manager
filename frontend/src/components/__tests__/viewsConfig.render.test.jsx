// @vitest-environment jsdom
// Edit views: "Open Fields" (setup-hidden columns) goes through the same discard check as Cancel.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import ViewsConfig from "../ViewsConfig.jsx";

afterEach(cleanup);

const UUID = "0b5a2c1e-1111-2222-3333-444455556666";
const col = (key, label, order) => ({ key, label, enabled: true, order, type: "string" });
const SOURCE = {
  catalog: {
    projectId: "p",
    version: 1,
    fields: [
      { key: "status", name: "Status", origin: "builtin", category: "workflow" },
      { key: UUID, name: "Discipline", origin: "custom", hidden: true, category: "customAttributes" },
    ],
  },
};
const VIEW = {
  id: "v1", name: "My review", visibility: "private", version: 4, canEdit: true, canEditBase: false,
  query: "", columns: [col("status", "Status", 1), col(UUID, "Discipline", 2)],
  filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
};

function renderViews() {
  const api = { get: vi.fn(async () => ({})), put: vi.fn() };
  const onOpenSetupFields = vi.fn();
  render(
    <ViewsConfig
      api={api}
      initialListing={{ views: [VIEW] }}
      initialViewId="v1"
      fieldSource={SOURCE}
      onReloadFields={vi.fn()}
      onCancel={vi.fn()}
      onSaved={vi.fn()}
      onOpenSetupFields={onOpenSetupFields}
    />
  );
  return { onOpenSetupFields };
}

describe("ViewsConfig Open Fields", () => {
  it("goes straight to setup when nothing is unsaved", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const { onOpenSetupFields } = renderViews();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onOpenSetupFields).toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("asks before dropping unsaved changes, and stays when the user says no", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { onOpenSetupFields } = renderViews();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("switch", { name: "Show Status" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/unsaved changes/));
    expect(onOpenSetupFields).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(onOpenSetupFields).toHaveBeenCalled();
    confirm.mockRestore();
  });
});
