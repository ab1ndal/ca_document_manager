// @vitest-environment jsdom
// Live presence on the mounted grid (spec 2026-12-11-live-presence-design.md, "UI"): outlines as
// generated CSS (never a row re-render), the "Here now" bar (names, row labels, column headers,
// never ids), "not in this list", own other tab, and the focused cell reported to the page.
import React from "react";
import { describe, it, expect, afterEach, beforeAll, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import RFITable from "../RFITable.jsx";
import { initialPresence, presenceReducer } from "@/lib/presence";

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
const SLOW = { timeout: 4000 };

const REF = { id: "ref", key: "nya:ref", name: "Engr", type: "text" };
const FIELDS = [
  { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 0 },
  { key: "title", label: "Title", type: "string", enabled: true, order: 1 },
  { key: REF.key, label: REF.name, type: "nya-text", internal: REF, enabled: true, order: 2 },
];
const ROWS = [
  { id: "a", customIdentifier: "001", title: "Alpha", "nya:ref": "R-1" },
  { id: "b", customIdentifier: "002", title: "Beta", "nya:ref": "R-2" },
];
const entry = (extra = {}) => ({
  key: "k".repeat(16), person: "00000001", name: "Ana Ruiz", item: "a", label: "001",
  column: "nya:ref", where: "table", otherTab: false, ...extra,
});
const presenceOf = (...entries) => presenceReducer(initialPresence, { type: "event", data: { entries } });

function mount(props = {}) {
  let grid = null;
  const all = { data: ROWS, fields: FIELDS, lookups: {}, canEditInternal: true, onGridReadyApi: (api) => (grid = api), ...props };
  const utils = render(
    <div style={{ height: 600, width: 1200 }}>
      <RFITable {...all} />
    </div>
  );
  return { ...utils, grid: () => grid };
}

describe("RFITable presence", () => {
  it("no presence: no bar, no outline style", SLOW, async () => {
    const { container } = mount();
    await waitFor(() => expect(container.querySelector(".ag-row")).not.toBeNull());
    expect(screen.queryByRole("group", { name: "Here now" })).toBeNull();
    expect(container.querySelector("style[data-presence]")).toBeNull();
  });

  it("a teammate on a cell: outline CSS on that cell and a chip with name, row and column", SLOW, async () => {
    const { container } = mount({ presence: presenceOf(entry()) });
    await waitFor(() => expect(screen.getByRole("button", { name: "Ana Ruiz · RFI 001 · Engr" })).toBeTruthy());
    const chip = screen.getByRole("button", { name: "Ana Ruiz · RFI 001 · Engr" });
    expect(chip.textContent).toBe("AR");
    const style = container.querySelector("style[data-presence]").textContent;
    expect(style).toContain('[data-presence-grid] .ag-row[row-id="a"] .ag-cell[col-id="nya\\3a ref"]');
    expect(style).toContain('content: "Ana"');
  });

  it("a row this list doesn't show: bar only, 'not in this list'", SLOW, async () => {
    mount({ presence: presenceOf(entry({ item: "zz", label: "099" })) });
    await waitFor(() => expect(screen.getByRole("button", { name: "Ana Ruiz · RFI 099 · not in this list" })).toBeTruthy());
    expect(screen.getByRole("button", { name: /not in this list/ }).getAttribute("aria-disabled")).toBe("true");
  });

  it("own other tab: 'You (other tab)' in the bar, no outline", SLOW, async () => {
    const { container } = mount({ presence: presenceOf(entry({ otherTab: true })) });
    await waitFor(() => expect(screen.getByRole("button", { name: "You (other tab) · RFI 001" })).toBeTruthy());
    expect(container.querySelector("style[data-presence]")).toBeNull();
  });

  it("the detail panel: 'on RFI 001'", SLOW, async () => {
    mount({ presence: presenceOf(entry({ where: "panel", column: null })) });
    await waitFor(() => expect(screen.getByRole("button", { name: "Ana Ruiz · on RFI 001" })).toBeTruthy());
  });

  it("clicking a chip flashes their cell", SLOW, async () => {
    const h = mount({ presence: presenceOf(entry({ item: "b", label: "002", column: "title" })) });
    await waitFor(() => expect(h.grid()).not.toBeNull());
    const flash = vi.spyOn(h.grid(), "flashCells");
    fireEvent.click(await screen.findByRole("button", { name: "Ana Ruiz · RFI 002 · Title" }));
    expect(flash).toHaveBeenCalledTimes(1);
    const arg = flash.mock.calls[0][0];
    expect(arg.rowNodes[0].id).toBe("b");
    expect(arg.columns).toEqual(["title"]);
  });

  it("a focused cell is reported with the row's label and column", SLOW, async () => {
    const onPresence = vi.fn();
    const h = mount({ onPresence });
    await screen.findByText("Beta");
    act(() => h.grid().setFocusedCell(1, "title"));
    await waitFor(() => expect(onPresence).toHaveBeenCalled());
    expect(onPresence).toHaveBeenLastCalledWith({ item: "b", label: "002", column: "title" });
  });
});

describe("RFITable tools slot (compact layout)", () => {
  it("puts the ⓘ and 'Here now' into the page's slot, not above the grid", SLOW, async () => {
    const slot = document.createElement("div");
    slot.setAttribute("data-testid", "slot");
    document.body.appendChild(slot);
    try {
      const { container } = mount({ presence: presenceOf(entry()), toolsSlot: slot, onOpenRfi: () => {} });
      await waitFor(() => expect(slot.querySelector('[role="group"][aria-label="Here now"]')).not.toBeNull());
      expect(slot.querySelector('button[aria-label="How this table works"]')).not.toBeNull();
      expect(container.querySelector('[role="group"][aria-label="Here now"]')).toBeNull();
      expect(container.textContent).not.toContain("Row colour");
    } finally {
      slot.remove();
    }
  });

  it("slot not mounted yet (null): nothing shown, no strip", SLOW, async () => {
    const { container } = mount({ presence: presenceOf(entry()), toolsSlot: null, onOpenRfi: () => {} });
    await waitFor(() => expect(container.querySelector(".ag-row")).not.toBeNull());
    expect(screen.queryByRole("group", { name: "Here now" })).toBeNull();
    expect(screen.queryByRole("button", { name: "How this table works" })).toBeNull();
  });
});
