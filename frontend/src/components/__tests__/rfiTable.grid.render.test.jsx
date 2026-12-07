// @vitest-environment jsdom
// The real AG Grid, mounted: header filter on an NYA column, Enter / click opening the RFI,
// the "Back with NYA" pill and toolbar filter, and a cut note read in full before editing.
import React from "react";
import { describe, it, expect, afterEach, beforeAll, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import RFITable from "../RFITable.jsx";
import { BACK_PILL } from "@/lib/internalEditing";

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
afterEach(cleanup);

const STATUS = {
  id: "status", key: "nya:status", name: "NYA status", type: "choice",
  options: [{ id: "o2", label: "Open" }, { id: "o10", label: "In review" }],
};
const NOTES = { id: "notes", key: "nya:notes", name: "Addl Notes", type: "notes" };
const nya = (c, order) => ({ key: c.key, label: c.name, type: `nya-${c.type}`, internal: c, enabled: true, order });
const FIELDS = [
  { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 0 },
  { key: "title", label: "Title", type: "string", enabled: true, order: 1 },
  nya(STATUS, 2),
  nya(NOTES, 3),
];
const ROWS = [
  { id: "a", customIdentifier: "001", title: "Alpha", "nya:status": "o10" },
  { id: "b", customIdentifier: "002", title: "Beta", "nya:status": "o2", _backWithNya: "2026-03-14T18:00:00Z" },
  { id: "c", customIdentifier: "003", title: "Gamma", "nya:notes": "x".repeat(200), _internalTrunc: ["nya:notes"] },
];

function mount(props = {}) {
  let grid = null;
  const utils = render(
    <div style={{ height: 600, width: 1200 }}>
      <RFITable
        data={ROWS}
        fields={FIELDS}
        lookups={{}}
        onGridReadyApi={(api) => {
          grid = api;
        }}
        {...props}
      />
    </div>
  );
  return { ...utils, grid: () => grid };
}

const shownIds = (grid) => {
  const ids = [];
  grid.forEachNodeAfterFilterAndSort((n) => ids.push(n.data.id));
  return ids;
};

describe("RFITable on a mounted grid", () => {
  it("the header filter of a Choice column matches the label the cell shows", async () => {
    const { grid } = mount();
    await waitFor(() => expect(grid()).toBeTruthy());
    await act(async () => {
      await grid().setColumnFilterModel("nya:status", { filterType: "text", type: "contains", filter: "In review" });
      grid().onFilterChanged();
    });
    expect(shownIds(grid())).toEqual(["a"]);
  });

  it("a click on an ACC cell opens the RFI; Enter on a focused ACC cell does too", async () => {
    const onOpenRfi = vi.fn();
    const { grid } = mount({ onOpenRfi });
    await screen.findByText("Alpha");
    fireEvent.click(screen.getByText("Alpha"));
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }), expect.any(Array)));
    onOpenRfi.mockClear();
    const cell = screen.getByText("Beta").closest(".ag-cell");
    act(() => grid().setFocusedCell(1, "title"));
    fireEvent.keyDown(cell, { key: "Enter" });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }), expect.any(Array)));
  });

  it("a click on an editable NYA cell does not open the RFI; read-only it does", async () => {
    const onOpenRfi = vi.fn();
    mount({ onOpenRfi, canEditInternal: true });
    await screen.findByText("In review");
    fireEvent.click(screen.getByText("In review"));
    await new Promise((r) => setTimeout(r, 50));
    expect(onOpenRfi).not.toHaveBeenCalled();
    cleanup();
    const again = vi.fn();
    mount({ onOpenRfi: again, canEditInternal: false });
    fireEvent.click(await screen.findByText("In review"));
    await waitFor(() => expect(again).toHaveBeenCalledTimes(1));
  });

  it("an RFI back with NYA shows the pill in words; the toolbar filter keeps only those rows", async () => {
    const { grid, rerender } = mount();
    const pill = await screen.findByText(BACK_PILL);
    expect(pill.getAttribute("title")).toMatch(/^Returned to NYA on \d\d\/\d\d\/2026/);
    expect(screen.getAllByText(BACK_PILL)).toHaveLength(1);
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable data={ROWS} fields={FIELDS} lookups={{}} backOnly />
      </div>
    );
    await waitFor(() => expect(shownIds(grid())).toEqual(["b"]));
  });

  it("double-click on a cut note asks for the whole text instead of editing the preview", async () => {
    const onEditCut = vi.fn();
    // jsdom has no layout: the grid renders only the first rows and columns
    const data = [ROWS[2], ROWS[0], ROWS[1]];
    const { grid } = mount({ canEditInternal: true, onEditCut, onOpenRfi: vi.fn(), fields: [FIELDS[0], FIELDS[3]], data });
    await screen.findByText("003");
    const cell = await waitFor(() => {
      const el = [...document.querySelectorAll('[col-id="nya:notes"]')].find((x) => x.closest('[row-id="c"]'));
      if (!el) throw new Error("notes cell not rendered");
      return el;
    });
    fireEvent.doubleClick(cell);
    await waitFor(() => expect(onEditCut).toHaveBeenCalledWith(expect.objectContaining({ id: "c" }), NOTES));
    expect(grid().getEditingCells()).toHaveLength(0);
  });
});
