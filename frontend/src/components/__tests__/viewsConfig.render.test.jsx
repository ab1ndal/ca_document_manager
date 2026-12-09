// @vitest-environment jsdom
// Edit views: no Columns card (a line links to Table columns, through the same discard check as
// Cancel), the saved search under Advanced, plain words for the rule and the narrowing.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import ViewsConfig from "../ViewsConfig.jsx";

afterEach(cleanup);

const col = (key, label, order) => ({ key, label, enabled: true, order, type: "string" });
const cond = (...all) => ({ v: 1, kind: "rfi", root: { all } });
const leaf = { field: "title", op: "contains", values: ["INC 3"] };
const VIEW = {
  id: "v1", name: "My review", visibility: "private", version: 4, canEdit: true, canEditBase: false,
  query: "", columns: [col("status", "Status", 1), col("title", "Title", 2)],
  filter: cond(), baseFilter: null,
};
const INC = {
  ...VIEW, id: "v2", name: "INC 3", visibility: "shared", position: 0, canEditBase: true, hasReview: true,
  query: "embed", baseFilter: { include: cond(leaf), review: cond(leaf) },
};

function renderViews({ views = [VIEW], initialViewId = "v1", onOpenColumns = vi.fn() } = {}) {
  const api = { get: vi.fn(async () => ({ fields: [], statusGroups: [], tagSets: [], people: [] })), put: vi.fn() };
  render(
    <ViewsConfig
      api={api}
      initialListing={{ views }}
      initialViewId={initialViewId}
      onCancel={vi.fn()}
      onSaved={vi.fn()}
      onOpenColumns={onOpenColumns}
    />
  );
  return { onOpenColumns, api };
}

describe("ViewsConfig page", () => {
  it("has no Columns card: a line links to Table columns for the view being edited", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const { onOpenColumns } = renderViews();
    await act(() => Promise.resolve());
    expect(screen.queryByRole("switch", { name: "Show Status" })).toBeNull();
    expect(screen.queryByText(/^Columns \(/)).toBeNull();
    expect(screen.getByText("Columns are set in Table columns.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onOpenColumns).toHaveBeenCalledWith("v1");
    confirm.mockRestore();
  });

  it("asks before dropping unsaved changes, and stays when the user says no", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { onOpenColumns } = renderViews();
    await act(() => Promise.resolve());
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/unsaved changes/));
    expect(onOpenColumns).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(onOpenColumns).toHaveBeenCalledWith("v1");
    confirm.mockRestore();
  });

  it("the header's How views work opens the help panel", async () => {
    renderViews();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "How views work" }));
    expect(await screen.findByRole("dialog", { name: "How views work" })).toBeTruthy();
  });

  it("without onOpenColumns the line stays, without a link", async () => {
    renderViews({ onOpenColumns: null });
    await act(() => Promise.resolve());
    expect(screen.getByText("Columns are set in Table columns.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open Table columns" })).toBeNull();
  });

  it("keeps the saved search under Advanced, closed while empty", async () => {
    renderViews();
    await act(() => Promise.resolve());
    const advanced = screen.getByRole("button", { name: "Advanced" });
    expect(advanced.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByLabelText("Saved search")).toBeNull();
    fireEvent.click(advanced);
    expect(screen.getByLabelText("Saved search")).toBeTruthy();
  });

  it("opens Advanced when the view has a saved search, and uses the new words", async () => {
    renderViews({ views: [INC], initialViewId: "v2" });
    await act(() => Promise.resolve());
    expect(screen.getByRole("button", { name: "Advanced" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByLabelText("Saved search").value).toBe("embed");
    expect(screen.getByText("Narrow this view")).toBeTruthy();
    expect(screen.getByText("The rule")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "List RFIs when" })).toBeTruthy();
    expect(screen.getByLabelText("Send to Needs review when…")).toBeTruthy();
    const text = document.body.textContent;
    for (const old of ["Base filter", "Use a review pile", "Send to review", "Has a review pile", "Include"]) {
      expect(text).not.toContain(old);
    }
  });
});
