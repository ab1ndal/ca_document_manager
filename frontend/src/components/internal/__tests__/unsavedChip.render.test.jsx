// @vitest-environment jsdom
// The unsaved-changes chip: Discard all asks first, naming how many changes are lost.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import UnsavedChip from "../UnsavedChip.jsx";

afterEach(cleanup);

const fields = [{ key: "nya:c1", internal: { id: "c1", name: "Engr" } }];
const edits = {
  a: { key: "nya:c1", rfiId: "r1", status: "failed" },
  b: { key: "nya:c1", rfiId: "r2", status: "conflict" },
  c: { key: "nya:c1", rfiId: "r3", status: "saving" },
};

describe("UnsavedChip", () => {
  it("Discard all confirms with the count before discarding", () => {
    const onDiscardAll = vi.fn();
    render(<UnsavedChip edits={edits} fields={fields} onDiscardAll={onDiscardAll} />);
    expect(screen.getByText("2 changes not saved")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Discard all" }));
    expect(onDiscardAll).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("Discard 2 NYA changes?");
    expect(dialog.textContent).toContain("These 2 changes were never saved");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(onDiscardAll).toHaveBeenCalledTimes(1);
    expect(onDiscardAll.mock.calls[0][0].map((e) => e.rfiId)).toEqual(["r1", "r2"]);
  });

  it("Cancel keeps every change", () => {
    const onDiscardAll = vi.fn();
    render(<UnsavedChip edits={{ a: edits.a }} fields={fields} onDiscardAll={onDiscardAll} />);
    fireEvent.click(screen.getByRole("button", { name: "Discard all" }));
    expect(screen.getByRole("dialog").textContent).toContain("Discard 1 NYA change?");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDiscardAll).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
