// @vitest-environment jsdom
// The detail panel lists a cell's auto-fill suggestions (`suggest` of the values read) with
// Add (a normal save of the value plus it), Add all and Dismiss (the view's handler).
import React from "react";
import { describe, it, expect, vi, afterEach } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import InternalFields from "../internal/InternalFields.jsx";

afterEach(cleanup);

const REF = { id: "ref", key: "nya:ref", name: "Reference detail", type: "text" };
const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

function mount(props = {}) {
  const all = {
    api: { get: vi.fn(async () => ({ fields: [{ key: "nya:ref", value: "typed", version: 2, suggest: ["1/S1", "2/S2"] }] })) },
    viewId: "v1",
    rfiId: "r1",
    columns: [REF],
    edits: {},
    canEdit: true,
    onSave: vi.fn(async (column, value) => ({ value, version: 3 })),
    onRetry: vi.fn(),
    onDiscard: vi.fn(),
    onDismiss: vi.fn(async () => {}),
    ...props,
  };
  render(<InternalFields {...all} />);
  return all;
}

describe("auto-fill suggestions in the detail panel", () => {
  it("lists them; Add saves the value with it and drops it from the list", async () => {
    const p = mount();
    await flush();
    const list = screen.getByRole("list", { name: "Found in ACC, not in this field" });
    expect(list.textContent).toContain("1/S1");
    fireEvent.click(screen.getByRole("button", { name: "Add 1/S1" }));
    await flush();
    expect(p.onSave).toHaveBeenCalledWith(REF, "typed; 1/S1", 2, "typed");
    expect(screen.queryByRole("button", { name: "Add 1/S1" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add 2/S2" })).toBeTruthy();
  });

  it("Add all saves every one", async () => {
    const p = mount();
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add all" }));
    await flush();
    expect(p.onSave).toHaveBeenCalledWith(REF, "typed; 1/S1; 2/S2", 2, "typed");
    expect(screen.queryByRole("list", { name: "Found in ACC, not in this field" })).toBeNull();
  });

  it("Dismiss hands one to the view and drops it", async () => {
    const p = mount();
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss 2/S2" }));
    await flush();
    expect(p.onDismiss).toHaveBeenCalledWith(REF, ["2/S2"]);
    expect(screen.queryByRole("button", { name: "Add 2/S2" })).toBeNull();
  });

  it("read-only viewers see no suggestions", async () => {
    mount({ canEdit: false });
    await flush();
    expect(screen.queryByRole("list", { name: "Found in ACC, not in this field" })).toBeNull();
  });
});
