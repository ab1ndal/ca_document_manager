// @vitest-environment jsdom
// The real AG Grid, mounted: header filter on an NYA column, Enter / click opening the RFI,
// the "Back with NYA" pill and toolbar filter, and a cut note read in full before editing.
import React from "react";
import { describe, it, expect, afterEach, beforeAll, onTestFinished, vi } from "vitest";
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
const TEXT = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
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

  it("a click on an ACC cell only selects; a double-click or Enter opens the RFI", async () => {
    const onOpenRfi = vi.fn();
    const { grid } = mount({ onOpenRfi });
    await screen.findByText("Alpha");
    fireEvent.click(screen.getByText("Alpha"), { detail: 1 });
    await new Promise((r) => setTimeout(r, 50));
    expect(onOpenRfi).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Alpha"), { detail: 2 });
    fireEvent.doubleClick(screen.getByText("Alpha"), { detail: 2 });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }), expect.any(Array)));
    expect(onOpenRfi).toHaveBeenCalledTimes(1);
    onOpenRfi.mockClear();
    const cell = screen.getByText("Beta").closest(".ag-cell");
    act(() => grid().setFocusedCell(1, "title"));
    fireEvent.keyDown(cell, { key: "Enter" });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }), expect.any(Array)));
  });

  it("one click on an editable NYA cell edits it in place; a read-only one only selects", async () => {
    for (const canEditInternal of [true, false]) {
      const onOpenRfi = vi.fn();
      const { grid } = mount({ onOpenRfi, canEditInternal, fields: [FIELDS[0], { ...nya(TEXT, 1) }], data: [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }] });
      fireEvent.click(await screen.findByText("R-7"), { detail: 1 });
      await new Promise((r) => setTimeout(r, 50));
      expect(onOpenRfi).not.toHaveBeenCalled();
      expect(grid().getEditingCells()).toHaveLength(canEditInternal ? 1 : 0);
      if (canEditInternal) {
        await waitFor(() => expect(document.querySelector(".ag-cell-inline-editing input")).toBeTruthy());
        act(() => grid().stopEditing(true));
      }
      cleanup();
    }
  });

  it("column widths are measured in the font the headers really render in", async () => {
    const style = document.createElement("style");
    style.textContent = ".ag-header-cell-text { font: 600 15px Manrope, sans-serif; }";
    document.head.appendChild(style);
    onTestFinished(() => style.remove());
    const fonts = [];
    vi.stubGlobal("OffscreenCanvas", class {
      getContext() {
        return { set font(f) { fonts.push(f); }, measureText: (t) => ({ width: t.length * 9 }) };
      }
    });
    onTestFinished(() => vi.unstubAllGlobals());
    mount({ fields: [FIELDS[0], { key: "x", label: "Responsibility matrix", type: "string", enabled: true, order: 1 }], data: [ROWS[0]] });
    await screen.findByText("001");
    await waitFor(() => expect(fonts.some((f) => f.includes("600") && f.includes("15px") && f.includes("Manrope"))).toBe(true));
  });

  it("one click on a Choice cell opens its option list at once", async () => {
    // jsdom has no layout (offsetParent is always null): the list is placed against the body
    const offsetParent = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetParent");
    Object.defineProperty(HTMLElement.prototype, "offsetParent", { configurable: true, get: () => document.body });
    onTestFinished(() => Object.defineProperty(HTMLElement.prototype, "offsetParent", offsetParent));
    const { grid } = mount({ canEditInternal: true, onOpenRfi: vi.fn(), fields: [FIELDS[0], FIELDS[2]], data: [ROWS[0]] });
    fireEvent.click(await screen.findByText("In review"), { detail: 1 });
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
    await waitFor(() => expect(document.querySelector(".ag-select-list")).toBeTruthy());
    expect(document.querySelector(".ag-select-list").textContent).toContain("Open");
    act(() => grid().stopEditing(true));
  });

  it("a click on a control inside an NYA cell (Retry) never starts its editor", async () => {
    const onRetryInternal = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7", _editState: { "nya:ref": "failed" } }];
    const { grid } = mount({ canEditInternal: true, onRetryInternal, fields: [FIELDS[0], nya(TEXT, 1)], data });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }), { detail: 1 });
    await new Promise((r) => setTimeout(r, 50));
    expect(onRetryInternal).toHaveBeenCalledTimes(1);
    expect(grid().getEditingCells()).toHaveLength(0);
  });

  it("double-click on an NYA cell: the first click's editor is cancelled (nothing saved, nothing reserved), the RFI opens", async () => {
    const onOpenRfi = vi.fn();
    const onEditInternal = vi.fn();
    const cellLock = { begin: vi.fn(() => ({ h: 1 })), input: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => ({})) };
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }];
    const { grid } = mount({ onOpenRfi, onEditInternal, cellLock, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1)], data });
    fireEvent.click(await screen.findByText("R-7"), { detail: 1 });
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.click(input, { detail: 2 });
    fireEvent.doubleClick(input, { detail: 2 });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }), expect.any(Array)));
    await new Promise((r) => setTimeout(r, 50));
    expect(onOpenRfi).toHaveBeenCalledTimes(1);
    expect(grid().getEditingCells()).toHaveLength(0);
    expect(onEditInternal).not.toHaveBeenCalled();
    expect(cellLock.begin).toHaveBeenCalledWith(expect.objectContaining({ lockOn: "input" }));
    expect(cellLock.input).not.toHaveBeenCalled();
    expect(cellLock.end).toHaveBeenCalled();
  });

  it("a double-click inside an editor in use (selecting a word) leaves it open", async () => {
    const onOpenRfi = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }];
    const { grid } = mount({ onOpenRfi, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1)], data });
    await screen.findByText("R-7");
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" })); // Enter / typing
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.doubleClick(input, { detail: 2 });
    await new Promise((r) => setTimeout(r, 50));
    expect(onOpenRfi).not.toHaveBeenCalled();
    expect(grid().getEditingCells()).toHaveLength(1);
    act(() => grid().stopEditing(true));
  });

  // Double-click by provenance, not by time: the click pair's first click opened the editor.
  async function clickOpen(props = {}) {
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }];
    const onOpenRfi = vi.fn();
    const { grid } = mount({ onOpenRfi, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1)], data, ...props });
    fireEvent.click(await screen.findByText("R-7"), { detail: 1 });
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    return { grid, input, onOpenRfi };
  }

  it("a slow double-click (the OS allows it) still opens the item and cancels its editor", async () => {
    const { grid, input, onOpenRfi } = await clickOpen();
    await new Promise((r) => setTimeout(r, 900));
    fireEvent.click(input, { detail: 2 });
    fireEvent.doubleClick(input, { detail: 2 });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledTimes(1));
    expect(grid().getEditingCells()).toHaveLength(0);
  });

  it("a new click pair inside an editor already open selects text, even right after it opened", async () => {
    const { grid, input, onOpenRfi } = await clickOpen();
    fireEvent.click(input, { detail: 1 });
    fireEvent.click(input, { detail: 2 });
    fireEvent.doubleClick(input, { detail: 2 });
    await new Promise((r) => setTimeout(r, 50));
    expect(onOpenRfi).not.toHaveBeenCalled();
    expect(grid().getEditingCells()).toHaveLength(1);
    act(() => grid().stopEditing(true));
  });

  it("a double-click landing in a shortened note's editor (opened after its full text loaded) opens the item", async () => {
    // jsdom has no layout (offsetParent is always null): the popup is placed against the body
    const offsetParent = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetParent");
    Object.defineProperty(HTMLElement.prototype, "offsetParent", { configurable: true, get: () => document.body });
    onTestFinished(() => Object.defineProperty(HTMLElement.prototype, "offsetParent", offsetParent));
    const onEditCut = vi.fn();
    const onOpenRfi = vi.fn();
    const props = { canEditInternal: true, onEditCut, onOpenRfi, fields: [FIELDS[0], FIELDS[3]], onGridReadyApi: () => {} };
    let gridApi = null;
    const { rerender } = render(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable {...props} data={[ROWS[2]]} lookups={{}} onGridReadyApi={(api) => { gridApi = api; }} />
      </div>
    );
    const cell = await waitFor(() => {
      const el = document.querySelector('[row-id="c"] [col-id="nya:notes"]');
      if (!el) throw new Error("notes cell not rendered");
      return el;
    });
    fireEvent.click(cell, { detail: 1 });
    await waitFor(() => expect(onEditCut).toHaveBeenCalled());
    // what the page does once the whole text loaded: the row is whole, then the editor opens
    rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable {...props} data={[{ ...ROWS[2], _internalTrunc: [] }]} lookups={{}} onGridReadyApi={(api) => { gridApi = api; }} />
      </div>
    );
    await new Promise((r) => setTimeout(r, 20));
    act(() => gridApi.startEditingCell({ rowIndex: 0, colKey: "nya:notes" }));
    const popup = await waitFor(() => {
      const el = document.querySelector(".ag-popup-editor textarea");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.click(popup, { detail: 2 });
    fireEvent.doubleClick(popup, { detail: 2 });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "c" }), expect.any(Array)));
    expect(gridApi.getEditingCells()).toHaveLength(0);
  });

  it("Tab saves the edit and moves focus to the next cell without opening it", async () => {
    const NOTE = { id: "note", key: "nya:note", name: "Our note", type: "text" };
    const onEditInternal = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7", "nya:note": "N-1" }];
    const { grid } = mount({ onEditInternal, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1), nya(NOTE, 2)], data });
    const text = await screen.findByText("R-7");
    act(() => grid().setFocusedCell(0, "nya:ref")); // the click's mousedown focuses the cell
    fireEvent.click(text, { detail: 1 });
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.input(input, { target: { value: "R-8" } });
    fireEvent.keyDown(input, { key: "Tab" });
    await waitFor(() => expect(onEditInternal).toHaveBeenCalledTimes(1));
    expect(onEditInternal.mock.calls[0][2]).toBe("R-8");
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells()).toHaveLength(0);
    expect(grid().getFocusedCell().column.getColId()).toBe("nya:note");
  });

  it("the cell is reserved at the first input, not when the click opens the editor; a refusal closes it", async () => {
    let begun = null;
    const cellLock = {
      begin: vi.fn((arg) => {
        begun = arg;
        return { h: 1 };
      }),
      input: vi.fn(() => begun.cancelEditor()), // the hook's refused first input
      end: vi.fn(),
      saveOptions: vi.fn(() => ({})),
    };
    const onEditInternal = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }];
    const { grid } = mount({ cellLock, onEditInternal, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1)], data });
    fireEvent.click(await screen.findByText("R-7"), { detail: 1 });
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    await waitFor(() => expect(cellLock.begin).toHaveBeenCalledWith(expect.objectContaining({ lockOn: "input" })));
    expect(cellLock.input).not.toHaveBeenCalled();
    fireEvent.input(input, { target: { value: "R-77" } });
    expect(cellLock.input).toHaveBeenCalledWith({ h: 1 });
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(0));
    expect(onEditInternal).not.toHaveBeenCalled();
  });

  // The commit barrier: a save never overtakes the first input's reservation.
  function barrierLock() {
    const state = { pending: null, begun: null, grant: null };
    const lock = {
      begin: vi.fn((arg) => {
        state.begun = arg;
        return { h: 1 };
      }),
      input: vi.fn(() => {
        state.pending = new Promise((r) => {
          state.grant = r;
        }).then((kind) => {
          state.pending = null;
          if (kind === "refused") state.begun.cancelEditor(); // what the hook does
          return kind;
        });
      }),
      lockPending: vi.fn(() => state.pending),
      whenLocked: vi.fn(() => null),
      end: vi.fn(),
      saveOptions: vi.fn(() => ({ lease: "L", session: "S" })),
    };
    return { lock, state };
  }
  async function openTyped(props) {
    const NOTE = { id: "note", key: "nya:note", name: "Our note", type: "text" };
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7", "nya:note": "N-1" }];
    const { grid } = mount({ canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1), nya(NOTE, 2)], data, ...props });
    const text = await screen.findByText("R-7");
    act(() => grid().setFocusedCell(0, "nya:ref"));
    fireEvent.click(text, { detail: 1 });
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.input(input, { target: { value: "R-8" } });
    return { grid, input };
  }

  it("Tab right after the first input waits for the reservation, then saves with it and moves", async () => {
    const { lock, state } = barrierLock();
    const onEditInternal = vi.fn();
    const { grid, input } = await openTyped({ cellLock: lock, onEditInternal });
    expect(lock.input).toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Tab" });
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells()).toHaveLength(1);
    expect(onEditInternal).not.toHaveBeenCalled();
    await act(async () => state.grant("held"));
    await waitFor(() => expect(onEditInternal).toHaveBeenCalledTimes(1));
    expect(onEditInternal.mock.calls[0][3]).toMatchObject({ lease: "L", session: "S" });
    expect(grid().getEditingCells()).toHaveLength(0);
    expect(grid().getFocusedCell().column.getColId()).toBe("nya:note");
  });

  it("Enter right after the first input, then a refusal: nothing saved, the editor closes", async () => {
    const { lock, state } = barrierLock();
    const onEditInternal = vi.fn();
    const { grid, input } = await openTyped({ cellLock: lock, onEditInternal });
    fireEvent.keyDown(input, { key: "Enter" });
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells()).toHaveLength(1);
    await act(async () => state.grant("refused"));
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(0));
    await new Promise((r) => setTimeout(r, 30));
    expect(onEditInternal).not.toHaveBeenCalled();
  });

  it("a save that closes the editor otherwise (a click elsewhere) waits for the answer", async () => {
    for (const answer of [{ kind: "held", options: { lease: "L2", session: "S" } }, { kind: "refused" }]) {
      const { lock } = barrierLock();
      let settle;
      lock.whenLocked = vi.fn(() => new Promise((r) => {
        settle = r;
      }));
      const onEditInternal = vi.fn();
      const { grid } = await openTyped({ cellLock: lock, onEditInternal });
      act(() => grid().stopEditing(false));
      await waitFor(() => expect(lock.whenLocked).toHaveBeenCalledWith("a", "ref"));
      expect(onEditInternal).not.toHaveBeenCalled();
      await act(async () => settle(answer));
      await new Promise((r) => setTimeout(r, 20));
      if (answer.kind === "held") {
        expect(onEditInternal).toHaveBeenCalledTimes(1);
        expect(onEditInternal.mock.calls[0][3]).toMatchObject({ lease: "L2", baseValue: "R-7" });
      } else {
        expect(onEditInternal).not.toHaveBeenCalled();
      }
      cleanup();
    }
  });

  it("typing on a selected cell starts an editor that reserves its cell at once", async () => {
    const cellLock = { begin: vi.fn(() => ({ h: 1 })), input: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => ({})) };
    const data = [{ id: "a", customIdentifier: "001", "nya:ref": "R-7" }];
    const { grid } = mount({ cellLock, canEditInternal: true, fields: [FIELDS[0], nya(TEXT, 1)], data });
    const cell = (await screen.findByText("R-7")).closest(".ag-cell");
    act(() => grid().setFocusedCell(0, "nya:ref"));
    fireEvent.keyDown(cell, { key: "x" });
    await waitFor(() => expect(cellLock.begin).toHaveBeenCalledTimes(1));
    expect(cellLock.begin.mock.calls[0][0].lockOn).toBeUndefined();
    act(() => grid().stopEditing(true));
  });

  // The traced bug (2026-12-11): AG Grid dispatches `rowClicked` on a zero-delay timer, so the
  // second click of a double-click reached the row handler after the dblclick had opened the
  // inline editor; the editor had unmounted the cell's content (the click's target), so the
  // NYA-cell check `target.closest('[col-id^="nya:"]')` found nothing and the RFI opened.
  it("a click on an NYA cell whose editor opens in the same turn never opens the RFI (traced bug)", async () => {
    const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
    const onOpenRfi = vi.fn();
    const data = [{ id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-7" }];
    const { grid } = mount({ onOpenRfi, canEditInternal: true, data, fields: [FIELDS[0], nya(REF, 1)] });
    const target = await screen.findByText("R-7");
    act(() => {
      fireEvent.click(target, { detail: 1 });
      grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }); // what the dblclick does
    });
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(target.isConnected).toBe(false); // the editor replaced the clicked content
    expect(onOpenRfi).not.toHaveBeenCalled();
    act(() => grid().stopEditing(true));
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

  it("one click on a cut note asks for the whole text instead of editing the preview", async () => {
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
    fireEvent.click(cell, { detail: 1 });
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
