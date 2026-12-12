// @vitest-environment jsdom
// Auto-fill suggestions ("+N" in an NYA cell) live in the row's `_suggest`, not in the cell's
// value: a row update that changes only them (a dismiss, a reload) must redraw the cell, which
// AG Grid's value check alone would skip.
import React from "react";
import { describe, it, expect, afterEach, beforeAll } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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

const REF = { id: "ref", key: "nya:ref", name: "Reference detail", type: "text" };
const FIELDS = [
  { key: "customIdentifier", label: "RFI #", type: "string", enabled: true, order: 0 },
  { key: "nya:ref", label: REF.name, type: "nya-text", internal: REF, enabled: true, order: 1 },
];
// stable like the page's: a new lookups object redraws every cell (names arrived)
const LOOKUPS = {};
const NOOP = () => {};
const row = (extra = {}) => ({ id: "a", customIdentifier: "001", "nya:ref": "3/S-501", ...extra });

function mount(rows) {
  const ui = (r) => (
    <div style={{ height: 600, width: 1200 }}>
      <RFITable data={r} fields={FIELDS} lookups={LOOKUPS} canEditInternal onDismissSuggestions={NOOP} />
    </div>
  );
  const { rerender } = render(ui(rows));
  return (r) => rerender(ui(r));
}

function Stateful() {
  const [rows, setRows] = React.useState([row({ _suggest: { "nya:ref": ["4/S-502"] } })]);
  const dismiss = React.useCallback(async () => {
    await Promise.resolve(); // the dismiss route
    setRows([row()]);
  }, []);
  return (
    <div style={{ height: 600, width: 1200 }}>
      <RFITable data={rows} fields={FIELDS} lookups={LOOKUPS} canEditInternal onDismissSuggestions={dismiss} />
    </div>
  );
}

describe("RFITable auto-fill suggestions", () => {
  it("the cell's dismiss removes the +N once the row drops them", async () => {
    render(<Stateful />);
    expect(await screen.findByText("+1")).toBeTruthy();
    const x = screen.getByLabelText("Dismiss 1 found in ACC");
    fireEvent.mouseDown(x);
    fireEvent.mouseUp(x);
    fireEvent.click(x);
    await waitFor(() => expect(screen.queryByText("+1")).toBeNull());
  });

  it("a row update that only drops the suggestions removes the +N", async () => {
    const rerender = mount([row({ _suggest: { "nya:ref": ["4/S-502"] } })]);
    expect(await screen.findByText("+1")).toBeTruthy();
    rerender([row()]); // the dismiss: same value, no `_suggest`
    await waitFor(() => expect(screen.queryByText("+1")).toBeNull());
    expect(screen.getByText("3/S-501")).toBeTruthy();
  });

  it("a row update that only adds suggestions shows the +N", async () => {
    const rerender = mount([row()]);
    await screen.findByText("3/S-501");
    rerender([row({ _suggest: { "nya:ref": ["4/S-502", "5/S-503"] } })]);
    expect(await screen.findByText("+2")).toBeTruthy();
  });
});
