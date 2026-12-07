// @vitest-environment jsdom
// Setup -> Archived NYA columns: list, restore (off when the view is gone), duplicate-name
// rename, orphaned columns with Archive, and the one-sheet values export.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ArchivedColumnsSection from "../ArchivedColumnsSection.jsx";
import { ConflictError } from "@/lib/api";
import { exportRows, exportFileName, EMPTY_TEXT } from "@/lib/archivedColumns";

afterEach(cleanup);

const col = (over) => ({
  id: "c1", key: "nya:c1", name: "Engr", type: "text", scope: "view", viewId: "v1", viewName: "INC 3",
  options: null, archivedAt: "2026-12-03T17:14:00Z", archivedBy: "Ann Lee", version: 4, valueCount: 12,
  orphaned: false, ...over,
});

function stubApi(columns) {
  const api = {
    get: vi.fn(async (path) => {
      if (path.startsWith("/internal-columns?all=1")) return { columns };
      if (path.startsWith("/internal-columns/c1/values")) {
        return {
          column: columns[0],
          values: [{ rfiNumber: "0101", title: "Slab edge", viewName: "INC 3", value: "Bob", display: "Bob", updatedBy: "Ann Lee", updatedAt: "2026-12-01T18:00:00Z" }],
        };
      }
      if (path.startsWith("/fields")) return { projectId: "p1", version: 1, fields: [] };
      if (path === "/internal-columns") return { columns: [] };
      throw new Error(`unexpected GET ${path}`);
    }),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
  };
  return api;
}

const renderSection = (api, extra = {}) =>
  render(<ArchivedColumnsSection api={api} projectId="p1" onToast={vi.fn()} {...extra} />);

describe("ArchivedColumnsSection", () => {
  it("lists archived columns with scope, count and who archived them", async () => {
    renderSection(stubApi([col(), col({ id: "c2", name: "Status", scope: "project", viewId: null, viewName: null, valueCount: 1 })]));
    const list = await screen.findByRole("list", { name: "Archived NYA columns" });
    expect(within(list).getByText("Engr")).toBeTruthy();
    expect(within(list).getByText("Text · View: INC 3 · 12 values")).toBeTruthy();
    expect(within(list).getByText("Text · Whole project · 1 value")).toBeTruthy();
    expect(within(list).getAllByText(/^Archived by Ann Lee, /)).toHaveLength(2);
    expect(screen.getByText(/brings its values back to every cell/)).toBeTruthy();
  });

  it("shows the empty state", async () => {
    renderSection(stubApi([]));
    expect(await screen.findByText(EMPTY_TEXT)).toBeTruthy();
  });

  it("turns Restore off with a reason when the view was deleted", async () => {
    renderSection(stubApi([col({ viewName: null })]));
    await screen.findByText("Text · View deleted · 12 values");
    const btn = screen.getByRole("button", { name: "Restore" });
    expect(btn.disabled).toBe(true);
    expect(screen.getByText(/Its view was deleted; Restore is off/)).toBeTruthy();
  });

  it("restores, reloads the list and the field source", async () => {
    const api = stubApi([col()]);
    renderSection(api);
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/internal-columns/c1/restore", { version: 4 }, undefined));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/fields?kind=rfi", undefined));
  });

  it("a duplicate name offers an inline rename", async () => {
    const api = stubApi([col()]);
    api.post.mockRejectedValueOnce(new ConflictError(null, { error: "duplicate_name", name: "Engr" }));
    renderSection(api);
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    expect(await screen.findByText(/Rename it first: another column is called Engr/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("New name for Engr"), { target: { value: "Engr (old)" } });
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith("/internal-columns/c1", { version: 4, name: "Engr (old)" }, undefined));
  });

  it("lists orphaned non-archived columns with Archive", async () => {
    const api = stubApi([col({ archivedAt: null, archivedBy: null, viewName: null, orphaned: true })]);
    renderSection(api);
    const list = await screen.findByRole("list", { name: "View deleted, not archived" });
    fireEvent.click(within(list).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/internal-columns/c1/archive", { version: 4 }, undefined));
  });

  it("exports values with labels, not ids", async () => {
    const api = stubApi([col()]);
    const save = vi.fn();
    const sheet = { rows: [], addRow: vi.fn((r) => { sheet.rows.push(r); return {}; }), getColumn: () => ({}) };
    const ExcelJS = { Workbook: class { addWorksheet() { return sheet; } xlsx = { writeBuffer: async () => "buf" }; } };
    renderSection(api, { save, loadExcel: async () => ({ default: ExcelJS }) });
    fireEvent.click(await screen.findByRole("button", { name: "Export values" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("buf", "NYA column - Engr.xlsx"));
    expect(sheet.rows[0]).toEqual(["RFI", "Title", "View", "Value", "Changed by", "Changed at"]);
    expect(sheet.rows[1].slice(0, 5)).toEqual(["0101", "Slab edge", "INC 3", "Bob", "Ann Lee"]);
  });
});

describe("archived column export helpers", () => {
  it("writes NYA dates as dates and choice labels", () => {
    const [row] = exportRows({ type: "date", scope: "project" }, [{ rfiNumber: "1", title: "t", value: "2026-12-01", display: "12/01/2026" }]);
    expect(row[2]).toBe("Whole project");
    expect(row[3]).toBeInstanceOf(Date);
    expect(exportFileName('a/b:"c"')).toBe("NYA column - a b c.xlsx");
  });
});
