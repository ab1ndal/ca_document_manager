// @vitest-environment jsdom
// Cell locks and live values on the mounted grid (plan 2026-12-06-cell-lock-live-updates.md,
// Task 7): a cell someone else edits is read-only, says who, refuses keys with one toast, never
// opens the RFI on Enter; Enter takes over (dialog) or continues here (own other tab); a
// teammate's value marks the cell for 1.5 s; focus and an open editor follow the RFI, not the
// row index; one status line speaks for the table.
import React from "react";
import { describe, it, expect, afterEach, beforeAll, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import RFITable from "../RFITable.jsx";
import { internalColumn } from "../internal/internalColumnDef.js";
import { FLASH_FADE_MS, FLASH_MS } from "@/lib/internalEditing";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const css = readFileSync(resolve(globalThis.process.cwd(), "src/index.css"), "utf8");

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
// the mounted grid is slow under a full parallel run
const SLOW = { timeout: 4000 };

const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
const NUM = { id: "n", key: "nya:n", name: "Rank", type: "number" };
const nya = (c, order) => ({ key: c.key, label: c.name, type: `nya-${c.type}`, internal: c, enabled: true, order });
const FIELDS = [
  { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 0 },
  { key: "title", label: "Title", type: "string", enabled: true, order: 1 },
  nya(REF, 2),
  nya(NUM, 3),
];
const ROWS = [
  { id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-1", "nya:n": 1 },
  { id: "b", customIdentifier: "002", title: "Beta", "nya:ref": "R-2", "nya:n": 2 },
  { id: "c", customIdentifier: "003", title: "Gamma", "nya:ref": "R-3", "nya:n": 3 },
];
const lockOn = (itemId, extra = {}) => ({
  [`${itemId}|nya:ref`]: {
    itemId, columnId: "ref", key: "nya:ref", name: "Maria Lopez", you: false, otherTab: false,
    lockId: "L1", expiresAt: Date.now() + 60000, ...extra,
  },
});

function mount(props = {}) {
  let grid = null;
  const all = {
    data: ROWS,
    fields: FIELDS,
    lookups: {},
    canEditInternal: true,
    onGridReadyApi: (api) => {
      grid = api;
    },
    ...props,
  };
  const utils = render(
    <div style={{ height: 600, width: 1200 }}>
      <RFITable {...all} />
    </div>
  );
  const rerender = (next) => {
    Object.assign(all, next);
    utils.rerender(
      <div style={{ height: 600, width: 1200 }}>
        <RFITable {...all} />
      </div>
    );
  };
  return { ...utils, rerender, grid: () => grid };
}

const cellOf = (text) => screen.getByText(text).closest(".ag-cell");
const focusedId = (grid) => {
  const f = grid.getFocusedCell();
  return f ? grid.getDisplayedRowAtIndex(f.rowIndex)?.data?.id : null;
};

describe("a cell someone else is editing", () => {
  it("is read-only, says who, and a key press says so once per 5 s", async () => {
    const onToast = vi.fn();
    const { grid } = mount({ locks: lockOn("b"), onToast, onOpenRfi: vi.fn() });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    expect(cell.textContent).toContain("Maria Lopez is editing");
    expect(cell.getAttribute("aria-readonly")).toBe("true");
    expect(cell.classList.contains("nya-editable")).toBe(false);
    expect(cellOf("R-1").getAttribute("aria-readonly")).toBe("false");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    fireEvent.keyDown(cell, { key: "x" });
    fireEvent.keyDown(cell, { key: "Backspace" });
    await waitFor(() => expect(onToast).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(grid().getEditingCells()).toHaveLength(0);
    expect(onToast).toHaveBeenCalledTimes(1);
    expect(onToast.mock.calls[0][0]).toBe("Maria Lopez is editing this cell right now. Try again when they finish.");
  });

  it("Enter never opens the RFI; the keys work without onOpenRfi too", async () => {
    for (const onOpenRfi of [vi.fn(), undefined]) {
      const onToast = vi.fn();
      const { grid } = mount({ locks: lockOn("b"), onToast, onOpenRfi });
      const cell = (await screen.findByText("R-2")).closest(".ag-cell");
      act(() => grid().setFocusedCell(1, "nya:ref"));
      fireEvent.keyDown(cell, { key: "Enter" });
      await new Promise((r) => setTimeout(r, 20));
      if (onOpenRfi) expect(onOpenRfi).not.toHaveBeenCalled();
      expect(onToast).toHaveBeenCalledTimes(1);
      expect(grid().getEditingCells()).toHaveLength(0);
      cleanup();
    }
  });

  it("a click only selects (the chip says who); a double-click opens the item", async () => {
    const onToast = vi.fn();
    const onOpenRfi = vi.fn();
    const { grid } = mount({ locks: lockOn("b"), onToast, onOpenRfi });
    const text = await screen.findByText("R-2");
    fireEvent.click(text, { detail: 1 });
    await new Promise((r) => setTimeout(r, 50));
    expect(grid().getEditingCells()).toHaveLength(0);
    expect(onOpenRfi).not.toHaveBeenCalled();
    fireEvent.doubleClick(text, { detail: 2 });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }), expect.any(Array)));
    expect(onToast).not.toHaveBeenCalled();
  });

  it("users who can't edit keep Enter opening the RFI", async () => {
    const onOpenRfi = vi.fn();
    const { grid } = mount({ locks: lockOn("b"), onOpenRfi, canEditInternal: false });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    fireEvent.keyDown(cell, { key: "Enter" });
    await waitFor(() => expect(onOpenRfi).toHaveBeenCalledTimes(1));
  });

  it("a lock that ends frees the cell (only that cell is redrawn)", async () => {
    const { rerender } = mount({ locks: lockOn("b") });
    await screen.findByText("Maria Lopez is editing");
    rerender({ locks: {} });
    await waitFor(() => expect(screen.queryByText("Maria Lopez is editing")).toBeNull());
    expect(cellOf("R-2").getAttribute("aria-readonly")).toBe("false");
  });
});

describe("take over", () => {
  it("Enter with take over opens the dialog; Cancel puts focus back on the same RFI", async () => {
    const onTakeOver = vi.fn(async () => true);
    const { grid } = mount({ locks: lockOn("b"), canTakeOver: true, onTakeOver, onToast: vi.fn() });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    fireEvent.keyDown(cell, { key: "Enter" });
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog.textContent).toContain("Take over from Maria Lopez?");
    expect(dialog.textContent).toContain("Their text that isn't saved stays with them and they'll see that you took over.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onTakeOver).not.toHaveBeenCalled();
    await waitFor(() => expect(focusedId(grid())).toBe("b"));
    expect(grid().getFocusedCell().column.getColId()).toBe("nya:ref");
  });

  it("Take over: asks the server, then opens the editor on that RFI", async () => {
    const onTakeOver = vi.fn(async () => true);
    const { grid } = mount({ locks: lockOn("b"), canTakeOver: true, onTakeOver, onToast: vi.fn() });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    fireEvent.keyDown(cell, { key: "F2" });
    await screen.findByRole("alertdialog");
    fireEvent.click(screen.getByRole("button", { name: "Take over" }));
    await waitFor(() => expect(onTakeOver).toHaveBeenCalledWith(expect.objectContaining({ id: "b" }), REF));
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
    const editing = grid().getEditingCells()[0];
    expect(grid().getDisplayedRowAtIndex(editing.rowIndex).data.id).toBe("b");
  });

  it("my other tab: Enter continues here at once (no dialog)", async () => {
    const onTakeOver = vi.fn(async () => true);
    const { grid } = mount({ locks: lockOn("b", { otherTab: true }), onTakeOver, onToast: vi.fn() });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    expect(cell.textContent).toContain("Editing in your other tab");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    fireEvent.keyDown(cell, { key: "Enter" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(onTakeOver).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
  });

  it("the chip's button opens the dialog too", async () => {
    mount({ locks: lockOn("b"), canTakeOver: true, onTakeOver: vi.fn(async () => true), onToast: vi.fn() });
    await screen.findByText("Maria Lopez is editing");
    fireEvent.click(screen.getByRole("button", { name: "Take over editing" }));
    expect((await screen.findByRole("alertdialog")).textContent).toContain("Take over from Maria Lopez?");
  });
});

describe("the editor and the cell's reservation", () => {
  it("opening an editor begins, Esc ends, a save sends the reservation", { timeout: 15000 }, async () => {
    const cellLock = { begin: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => ({ lease: "L", session: "S" })) };
    const onEditInternal = vi.fn();
    const { grid } = mount({ cellLock, onEditInternal });
    await screen.findByText("R-1");
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    await waitFor(() => expect(cellLock.begin).toHaveBeenCalledTimes(1), SLOW);
    const arg = cellLock.begin.mock.calls[0][0];
    expect(arg.row.id).toBe("a");
    expect(arg.column).toEqual(REF);
    // the grid says "started" before React has drawn the editor: its value reads once it is there
    await waitFor(() => expect(arg.readEditorValue()).toBe("R-1"), SLOW);
    act(() => grid().stopEditing(true));
    await waitFor(() => expect(cellLock.end).toHaveBeenCalledTimes(1), SLOW);
    expect(onEditInternal).not.toHaveBeenCalled();

    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    }, SLOW);
    fireEvent.input(input, { target: { value: "R-9" } });
    act(() => grid().stopEditing(false));
    await waitFor(() => expect(onEditInternal).toHaveBeenCalledTimes(1), SLOW);
    expect(cellLock.saveOptions).toHaveBeenCalledWith("a", "ref");
    // the reservation, and the value + version the editor opened with (the conflict check)
    expect(onEditInternal.mock.calls[0][3]).toEqual({ lease: "L", session: "S", baseVersion: null, baseValue: "R-1" });
  });

  it("a lock arriving for the cell open here (unlocked mode) leaves the editor alone", async () => {
    const { grid, rerender } = mount({});
    await screen.findByText("R-1");
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    await waitFor(() => expect(grid().getEditingCells()).toHaveLength(1));
    rerender({ locks: lockOn("a") });
    await new Promise((r) => setTimeout(r, 30));
    expect(grid().getEditingCells()).toHaveLength(1);
  });
});

describe("a teammate's value", () => {
  it("marks the cell for 1.5 s, then fades, then expires", async () => {
    const onFlashExpire = vi.fn();
    const at = Date.now();
    mount({ flash: { "b|nya:ref": at }, onFlashExpire });
    const cell = (await screen.findByText("R-2")).closest(".ag-cell");
    expect(cell.classList.contains("nya-flash")).toBe(true);
    expect(cellOf("R-1").classList.contains("nya-flash")).toBe(false);
    await waitFor(() => expect(cellOf("R-2").classList.contains("nya-flash-fade")).toBe(true), { timeout: 2500 });
    expect(cellOf("R-2").classList.contains("nya-flash")).toBe(false);
    await waitFor(() => expect(onFlashExpire).toHaveBeenCalledWith("b|nya:ref"), { timeout: 2500 });
  });

  it("the mark's time comes from the value's arrival, so a new renderer never restarts it", () => {
    const col = internalColumn(nya(REF, 0), true);
    const p = (age) => ({ colDef: col, data: { id: "a" }, context: { flash: { "a|nya:ref": Date.now() - age } } });
    expect(col.cellClass(p(100))).toContain("nya-flash");
    expect(col.cellClass(p(FLASH_MS + 10))).toContain("nya-flash-fade");
    expect(col.cellClass(p(FLASH_MS + 10))).not.toMatch(/nya-flash(\s|$)/);
    expect(col.cellClass(p(FLASH_MS + FLASH_FADE_MS + 10))).not.toContain("nya-flash");
  });

  it("reduced motion keeps the mark and drops only the fade", () => {
    expect(css).toMatch(/\.ag-cell\.nya-flash\s*\{[^}]*box-shadow/);
    expect(css).toMatch(/prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.nya-flash-fade[^}]*transition:\s*none/);
  });

  it("focus follows the RFI when a value re-sorts the rows", async () => {
    const { grid, rerender } = mount({});
    await screen.findByText("R-1");
    act(() => grid().applyColumnState({ state: [{ colId: "nya:n", sort: "asc" }] }));
    act(() => grid().setFocusedCell(1, "nya:ref")); // Beta
    expect(focusedId(grid())).toBe("b");
    rerender({ data: [ROWS[0], { ...ROWS[1], "nya:n": 9 }, ROWS[2]] }); // Beta sorts last
    await waitFor(() => expect(grid().getRowNode("b").rowIndex).toBe(2));
    await waitFor(() => expect(focusedId(grid())).toBe("b"));
  });

  it("an open editor stays on its RFI and keeps its text", async () => {
    const { grid, rerender } = mount({});
    await screen.findByText("R-1");
    act(() => grid().applyColumnState({ state: [{ colId: "nya:n", sort: "asc" }] }));
    act(() => grid().startEditingCell({ rowIndex: 1, colKey: "nya:ref" })); // Beta
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    });
    fireEvent.input(input, { target: { value: "typed" } });
    // another cell of the row being edited changes, and another row re-sorts above it
    rerender({ data: [{ ...ROWS[0], "nya:n": 5 }, { ...ROWS[1], "nya:n": 4 }, ROWS[2]] });
    await waitFor(() => expect(grid().getRowNode("b").rowIndex).toBe(1));
    rerender({ data: [{ ...ROWS[0], "nya:n": 5 }, { ...ROWS[1], "nya:n": 9 }, ROWS[2]] });
    await waitFor(() => expect(grid().getRowNode("b").rowIndex).toBe(2));
    await waitFor(() => {
      const cells = grid().getEditingCells();
      expect(cells).toHaveLength(1);
      expect(grid().getDisplayedRowAtIndex(cells[0].rowIndex).data.id).toBe("b");
    });
    expect(document.querySelector(".ag-cell-inline-editing input").value).toBe("typed");
  });
});

describe("the table's status line", () => {
  it("is always there and says the hook's words", async () => {
    const { rerender } = mount({});
    await screen.findByText("R-1");
    const status = document.querySelector('[role="status"][data-table-status]');
    expect(status).toBeTruthy();
    expect(status.className).toContain("sr-only");
    rerender({ announcement: { text: "Saved. Others can edit this cell now.", at: 1 } });
    expect(status.textContent).toBe("Saved. Others can edit this cell now.");
  });

  it("names a teammate's change to the focused cell only", async () => {
    const { grid, rerender } = mount({});
    await screen.findByText("R-1");
    act(() => grid().setFocusedCell(1, "nya:ref"));
    rerender({
      data: [ROWS[0], { ...ROWS[1], "nya:ref": "R-22" }, ROWS[2]],
      flash: { "b|nya:ref": Date.now() },
      lastChange: { "b|nya:ref": { updatedBy: "Maria Lopez", updatedAt: null } },
    });
    const status = document.querySelector("[data-table-status]");
    await waitFor(() => expect(status.textContent).toBe("Our ref changed by Maria Lopez"));
    rerender({
      data: [{ ...ROWS[0], "nya:ref": "R-11" }, { ...ROWS[1], "nya:ref": "R-22" }, ROWS[2]],
      flash: { "b|nya:ref": Date.now(), "a|nya:ref": Date.now() },
      lastChange: { "b|nya:ref": { updatedBy: "Maria Lopez" }, "a|nya:ref": { updatedBy: "Alex Chen" } },
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(status.textContent).toBe("Our ref changed by Maria Lopez");
  });

  it("a live value arriving while the editor is open: the save keeps the version it opened with", { timeout: 15000 }, async () => {
    const cellLock = { begin: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => ({ lease: "L", session: "S" })) };
    const onEditInternal = vi.fn();
    const rows = ROWS.map((r) => (r.id === "a" ? { ...r, _internal: { "nya:ref": 1 } } : r));
    const { grid, rerender } = mount({ cellLock, onEditInternal, data: rows });
    await screen.findByText("R-1");
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    const input = await waitFor(() => {
      const el = document.querySelector(".ag-cell-inline-editing input");
      expect(el).toBeTruthy();
      return el;
    }, SLOW);
    // a teammate's value (version 2) reaches the rows meanwhile
    rerender({ data: rows.map((r) => (r.id === "a" ? { ...r, "nya:ref": "R-teammate", _internal: { "nya:ref": 2 } } : r)) });
    fireEvent.input(input, { target: { value: "R-mine" } });
    act(() => grid().stopEditing(false));
    await waitFor(() => expect(onEditInternal).toHaveBeenCalledTimes(1), SLOW);
    // against version 1: the server answers a conflict instead of overwriting the teammate
    expect(onEditInternal.mock.calls[0][3]).toMatchObject({ baseVersion: 1, baseValue: "R-1" });
  });

  it("a closed editor's base is dropped: a later \"+N\" add saves against the row's version", { timeout: 15000 }, async () => {
    const cellLock = { begin: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => null) };
    const onEditInternal = vi.fn();
    const rows = ROWS.map((r) => (r.id === "a" ? { ...r, _internal: { "nya:ref": 1 } } : r));
    const { grid, rerender } = mount({ cellLock, onEditInternal, data: rows });
    await screen.findByText("R-1");
    act(() => grid().startEditingCell({ rowIndex: 0, colKey: "nya:ref" }));
    await waitFor(() => expect(document.querySelector(".ag-cell-inline-editing input")).toBeTruthy(), SLOW);
    act(() => grid().stopEditing(true)); // Esc: nothing saved
    await waitFor(() => expect(cellLock.end).toHaveBeenCalled(), SLOW);
    // a teammate's value (version 2) arrives, then the "+N" button sets the cell (no editor)
    rerender({ data: rows.map((r) => (r.id === "a" ? { ...r, "nya:ref": "R-new", _internal: { "nya:ref": 2 } } : r)) });
    await screen.findByText("R-new");
    act(() => grid().getRowNode("a").setDataValue("nya:ref", "R-new; 1/S1.1"));
    await waitFor(() => expect(onEditInternal).toHaveBeenCalledTimes(1), SLOW);
    expect(onEditInternal.mock.calls[0][3]?.baseVersion).toBeUndefined();
  });
});
