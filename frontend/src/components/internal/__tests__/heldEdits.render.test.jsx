// @vitest-environment jsdom
// A held NYA edit (refused or taken over while someone else edits the cell) is never silent:
// the leave prompt and the unsaved chip count it and offer Retry.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import LeaveEditsDialog from "../LeaveEditsDialog.jsx";
import UnsavedChip from "../UnsavedChip.jsx";
import { leavePending, openProblems } from "@/lib/internalEditing";

afterEach(cleanup);

const fields = [{ key: "nya:c1", internal: { id: "c1", name: "Engr" } }];
const held = { key: "nya:c1", rfiId: "r1", status: "held", reason: "locked", by: "Maria Lopez", value: "typed" };

describe("held edits", () => {
  it("the leave prompt lists a held edit with Retry", () => {
    const onRetry = vi.fn();
    render(<LeaveEditsDialog pending={leavePending(openProblems({ a: held }), "INC 4")} onRetry={onRetry} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("1 change not saved");
    expect(dialog.textContent).toContain("Switching to INC 4 discards it.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("the unsaved chip counts it and Retry all includes it", () => {
    const onRetryAll = vi.fn();
    render(<UnsavedChip edits={{ a: held }} fields={fields} onRetryAll={onRetryAll} />);
    expect(screen.getByText("1 change not saved")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry all" }));
    expect(onRetryAll.mock.calls[0][0].map((e) => e.rfiId)).toEqual(["r1"]);
  });
});
