// @vitest-environment jsdom
// #22: New / Updated and the highlights sit as compact tags under the number, not in pinned
// columns of their own (those stay, hidden, for their sort / filter models); a view without
// its number column keeps the pinned columns.
import React from "react";
import { describe, it, expect, afterEach, beforeAll } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import RFITable from "../RFITable.jsx";

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
afterEach(async () => {
  await act(() => new Promise((r) => setTimeout(r, 0)));
  cleanup();
});

const NUMBER = { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 0 };
const TITLE = { key: "title", label: "Title", type: "string", enabled: true, order: 1 };
const FLAG_DEFS = [
  { key: "late", label: "Overdue response", color: "red", active: true },
  { key: "big", label: "Cost impact", color: "blue", active: true },
];
const ROWS = [
  { id: "a", customIdentifier: "001", title: "Alpha", newState: "new", flags: ["late", "big"] },
  { id: "b", customIdentifier: "002", title: "Beta", newState: "updated" },
  { id: "c", customIdentifier: "003", title: "Gamma" },
];

function mount(fields, rows = ROWS) {
  let grid = null;
  const ui = (f, r) => (
    <div style={{ height: 600, width: 1200 }}>
      <RFITable
        data={r}
        fields={f}
        lookups={{}}
        flagDefs={FLAG_DEFS}
        onGridReadyApi={(api) => {
          grid = api;
        }}
      />
    </div>
  );
  const { rerender } = render(ui(fields, rows));
  const get = () => grid;
  get.rerender = (f, r) => rerender(ui(f, r));
  return get;
}

const pinnedLeft = (grid) =>
  grid.getAllDisplayedColumns().filter((c) => c.getPinned() === "left").map((c) => c.getColId());
const shownIds = (grid) => {
  const ids = [];
  grid.forEachNodeAfterFilterAndSort((n) => ids.push(n.data.id));
  return ids;
};

describe("RFITable row marks under the number", () => {
  it("only the number column is frozen; its cell carries the state and highlight tags", async () => {
    const grid = mount([NUMBER, TITLE]);
    await screen.findByText("001");
    await waitFor(() => expect(grid()).toBeTruthy());
    expect(pinnedLeft(grid())).toEqual(["customIdentifier"]);
    expect(grid().getColumn("__newState").isVisible()).toBe(false);
    expect(grid().getColumn("__flags").isVisible()).toBe(false);

    const cell = screen.getByText("001").closest(".ag-cell");
    expect(cell.textContent).toContain("New");
    expect(cell.textContent).toContain("Overdue response");
    expect(cell.textContent).toContain("+1");
    // screen readers hear every highlight name; hover shows them too
    expect(cell.textContent).toContain("Highlights: Overdue response, Cost impact");
    expect(cell.querySelector("[title='Highlights: Overdue response, Cost impact']")).toBeTruthy();
    expect(cell.style.borderLeft).toContain("4px solid");

    expect(screen.getByText("Updated").closest(".ag-cell")).toBe(screen.getByText("002").closest(".ag-cell"));
    expect(screen.getByText("003").closest(".ag-cell").textContent).toBe("003");
  });

  it("the hidden columns still sort and filter by state and highlight", async () => {
    const grid = mount([NUMBER, TITLE]);
    await screen.findByText("001");
    await waitFor(() => expect(grid()).toBeTruthy());
    act(() => grid().applyColumnState({ state: [{ colId: "__newState", sort: "desc" }] }));
    await waitFor(() => expect(shownIds(grid())).toEqual(["b", "a", "c"]));
    await act(async () => {
      await grid().setColumnFilterModel("__flags", { filterType: "text", type: "contains", filter: "Cost" });
      grid().onFilterChanged();
    });
    expect(shownIds(grid())).toEqual(["a"]);
  });

  it("an updated row redraws its tags even when the number is unchanged (Mark all seen)", async () => {
    const fields = [NUMBER, TITLE]; // the same fields: only the rows change
    const grid = mount(fields);
    await screen.findByText("001");
    await waitFor(() => expect(grid()).toBeTruthy());
    expect(screen.getByText("001").closest(".ag-cell").textContent).toContain("New");
    // AG Grid skips a cell whose value is unchanged; the number cell never compares equal
    expect(grid().getColumn("customIdentifier").getColDef().equals("001", "001")).toBe(false);
    const seen = ROWS.map((r) => ({ ...r, newState: null }));
    await act(async () => grid.rerender(fields, seen));
    await waitFor(() => {
      expect(screen.queryByText("New")).toBeNull();
      expect(screen.queryByText("Updated")).toBeNull();
    });
    expect(screen.getByText("001").closest(".ag-cell").textContent).toContain("Overdue response");
  });

  it("dropping the number column from a mounted table shows the pinned columns again", async () => {
    const grid = mount([NUMBER, TITLE]);
    await screen.findByText("001");
    await waitFor(() => expect(grid()).toBeTruthy());
    expect(grid().getColumn("__newState").isVisible()).toBe(false);
    await act(async () => grid.rerender([TITLE], ROWS));
    await waitFor(() => expect(pinnedLeft(grid())).toEqual(["__newState", "__flags"]));
  });

  it("a view without its number column keeps the pinned New? and Highlights columns", async () => {
    const grid = mount([TITLE]);
    await screen.findByText("Alpha");
    await waitFor(() => expect(grid()).toBeTruthy());
    expect(pinnedLeft(grid())).toEqual(["__newState", "__flags"]);
  });
});
