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
// AG Grid React finishes opening an editor on a zero-delay timer (focus, editor tooltip): let it
// run before the grid is destroyed, or it reaches a destroyed grid (an uncaught error).
afterEach(async () => {
  await act(() => new Promise((r) => setTimeout(r, 0)));
  cleanup();
});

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

  it("zones by column: a click on an NYA cell only selects it, editable or not", async () => {
    for (const canEditInternal of [true, false]) {
      const onOpenRfi = vi.fn();
      mount({ onOpenRfi, canEditInternal });
      fireEvent.click(await screen.findByText("In review"));
      await new Promise((r) => setTimeout(r, 50));
      expect(onOpenRfi).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("Alpha")); // a source column still opens the RFI
      await waitFor(() => expect(onOpenRfi).toHaveBeenCalledTimes(1));
      cleanup();
    }
  });

  it("NYA columns are tinted; an editable one says so with a pencil and to screen readers", async () => {
    mount({ onOpenRfi: vi.fn(), canEditInternal: true });
    await screen.findByText("In review");
    const header = document.querySelector('.ag-header-cell[col-id="nya:status"]');
    expect(header.classList.contains("nya-header")).toBe(true);
    const cell = screen.getByText("In review").closest(".ag-cell");
    expect(cell.classList.contains("nya-cell")).toBe(true);
    expect(cell.classList.contains("nya-editable")).toBe(true);
    expect(screen.getByText("Alpha").closest(".ag-cell").classList.contains("nya-cell")).toBe(false);
    cleanup();
    mount({ onOpenRfi: vi.fn(), canEditInternal: false });
    await screen.findByText("In review");
    expect(screen.getByText("In review").closest(".ag-cell").getAttribute("aria-readonly")).toBe("true");
  });

  it("Enter on an editable NYA cell edits it, never opens the RFI", async () => {
    const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
    const onOpenRfi = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-7" }];
    const { grid } = mount({ onOpenRfi, canEditInternal: true, data, fields: [FIELDS[0], nya(REF, 1)] });
    const cell = (await screen.findByText("R-7")).closest(".ag-cell");
    act(() => grid().setFocusedCell(0, "nya:ref"));
    fireEvent.keyDown(cell, { key: "Enter" });
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
    expect(onOpenRfi).not.toHaveBeenCalled();
    act(() => grid().stopEditing(true));
  });

  it("names arriving while an editor is open keep it open; the re-sort waits for it to close", async () => {
    const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
    const data = [{ id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-7" }];
    const props = { canEditInternal: true, data, fields: [FIELDS[0], nya(REF, 1)] };
    const { grid, rerender } = mount(props);
    await screen.findByText("R-7");
    const sorts = vi.fn();
    grid().addEventListener("sortChanged", sorts);
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    await waitFor(() => expect(document.querySelector(".ag-cell-inline-editing input")).toBeTruthy());
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable {...props} lookups={{ users: { u1: "Maria Lopez" } }} onGridReadyApi={() => {}} />
      </div>
    );
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells()).toHaveLength(1);
    expect(sorts).not.toHaveBeenCalled();
    act(() => grid().stopEditing(true));
    await waitFor(() => expect(sorts).toHaveBeenCalledTimes(1));
  });

  it("Tab to the next NYA cell after names arrived keeps the new editor open; the re-sort waits", async () => {
    const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
    const NOTE = { id: "note", key: "nya:note", name: "Our note", type: "text" };
    const data = [{ id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-7", "nya:note": "N-1" }];
    const props = { canEditInternal: true, data, fields: [FIELDS[0], nya(REF, 1), nya(NOTE, 2)] };
    const { grid, rerender } = mount(props);
    await screen.findByText("R-7");
    const sorts = vi.fn();
    grid().addEventListener("sortChanged", sorts);
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    await waitFor(() => expect(document.querySelector(".ag-cell-inline-editing input")).toBeTruthy());
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable {...props} lookups={{ users: { u1: "Maria Lopez" } }} onGridReadyApi={() => {}} />
      </div>
    );
    await new Promise((r) => setTimeout(r, 30));
    act(() => { // what Tab does: stop this editor, open the next, before the stop event lands
      grid().stopEditing(false);
      grid().startEditingCell({ rowIndex: 0, colKey: "nya:note" });
    });
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells().map((c) => c.column.getColId())).toEqual(["nya:note"]);
    expect(sorts).not.toHaveBeenCalled();
    act(() => grid().stopEditing(true));
    await waitFor(() => expect(sorts).toHaveBeenCalledTimes(1));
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

  it("the tally strip's id filter keeps only its rows, with the Back filter on top", async () => {
    const { grid, rerender } = mount({ idFilter: ["a", "b"] });
    await screen.findByText("001");
    await waitFor(() => expect(shownIds(grid())).toEqual(["a", "b"]));
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable data={ROWS} fields={FIELDS} lookups={{}} idFilter={["a", "b"]} backOnly />
      </div>
    );
    await waitFor(() => expect(shownIds(grid())).toEqual(["b"]));
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable data={ROWS} fields={FIELDS} lookups={{}} idFilter={null} />
      </div>
    );
    await waitFor(() => expect(shownIds(grid())).toEqual(["a", "b", "c"]));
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

// Submittals one row per revision (plan 2026-12-06-submittals-per-revision.md, Task 7).
describe("RFITable with submittal revision rows", () => {
  const REASON = "earlier revision: ACC keeps this only for the current review round";
  const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "text" };
  const SUB_FIELDS = [
    { key: "number", label: "Number", type: "string", enabled: true, order: 0 },
    { key: "title", label: "Title", type: "string", enabled: true, order: 1 },
    { key: "statusLabel", label: "Source status", type: "string", enabled: true, order: 2 },
    nya(ENGR, 3),
  ];
  const SUB_ROWS = [
    { id: "k1", number: "03 30 00-12", revision: 1, isCurrentRevision: true, currentRevision: 1, state: "In review", title: "Rebar now", statusLabel: "Open", "nya:engr": "CD" },
    { id: "k0", number: "03 30 00-12", revision: 0, isCurrentRevision: false, currentRevision: 1, state: "Superseded", title: "Rebar then", statusLabel: null, _blank: { statusLabel: REASON }, "nya:engr": "AB" },
  ];

  // jsdom has no layout, so AG Grid keeps only the first row drawn: each case mounts one row
  async function mountSub(rows) {
    const { ItemKindProvider } = await import("@/hooks/useItemKind");
    return render(
      <ItemKindProvider kind="submittal">
        <div style={{ height: 600, width: 1200 }}>
          <RFITable data={rows} fields={SUB_FIELDS} lookups={{}} canEditInternal />
        </div>
      </ItemKindProvider>
    );
  }

  it("an earlier revision row: row-superseded class, rev suffix and 'Superseded by' line; NYA cells not muted", async () => {
    await mountSub([SUB_ROWS[1]]);
    await screen.findByText("Superseded by rev 1");
    const number = screen.getByText("Superseded by rev 1").closest(".ag-cell");
    expect(number.textContent).toBe("03 30 00-12 rev 0Superseded by rev 1");
    expect(number.closest(".ag-row").classList.contains("row-superseded")).toBe(true);
    expect((await screen.findByText("Rebar then")).closest(".ag-row").classList.contains("row-superseded")).toBe(true);
    // the NYA cell keeps its own class (the muting rule skips .nya-cell)
    expect(screen.getByText("AB").closest(".ag-cell").classList.contains("nya-cell")).toBe(true);
    expect(document.body.textContent).not.toMatch(/\bk[01]\b/);
  });

  it("the current revision row: no superseded class, no second line", async () => {
    await mountSub([SUB_ROWS[0]]);
    const title = await screen.findByText("Rebar now");
    expect(title.closest(".ag-row").classList.contains("row-superseded")).toBe(false);
    expect(screen.queryByText(/Superseded by/)).toBeNull();
  });

  it("a blank Source status on an earlier revision shows a dash that says why", async () => {
    await mountSub([SUB_ROWS[1]]);
    const dash = await screen.findByTitle(`Blank: ${REASON}`);
    expect(dash.textContent).toContain("—");
  });
});
