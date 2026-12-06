// @vitest-environment jsdom
// A held NYA edit (refused or taken over while someone else edits the cell) is never silent:
// the leave prompt and the unsaved chip count it and offer Retry.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import LeaveEditsDialog from "../LeaveEditsDialog.jsx";
import UnsavedChip from "../UnsavedChip.jsx";
import InternalCell from "../InternalCell.jsx";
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

describe("a held edit in its cell", () => {
  const colDef = { field: "nya:c1", context: { internal: { id: "c1", key: "nya:c1", name: "Engr", type: "text" } }, editable: () => true };
  const cell = (edit, context = {}) =>
    render(
      <InternalCell
        value={edit.value}
        data={{ id: "r1", _editState: { "nya:c1": "held" } }}
        colDef={colDef}
        context={{ canEditInternal: true, edits: { "r1|nya:c1": edit }, ...context }}
      />
    );

  it("refused while someone edits: Not saved + Retry", () => {
    const onRetryInternal = vi.fn();
    const lock = { itemId: "r1", key: "nya:c1", name: "Maria Lopez", you: false, expiresAt: Date.now() + 60000 };
    cell(held, { onRetryInternal, locks: { "r1|nya:c1": lock } });
    expect(document.body.textContent).toContain("Not saved");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetryInternal).toHaveBeenCalledWith("r1", colDef.context.internal);
  });

  it("taken over: 'Your change wasn't saved' with Retry and Review", () => {
    const onReviewInternal = vi.fn();
    cell({ ...held, reason: "taken_over", by: "Alex Chen" }, { onReviewInternal, locks: { "r1|nya:c1": { itemId: "r1", key: "nya:c1", name: "Alex Chen", expiresAt: Date.now() + 60000 } } });
    expect(document.body.textContent).toContain("Your change wasn't saved");
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(onReviewInternal).toHaveBeenCalledWith(expect.objectContaining({ id: "r1" }), colDef.context.internal);
  });

  it("the holder finished: their name, Retry or Review", () => {
    cell(held, { onReviewInternal: vi.fn(), onRetryInternal: vi.fn(), locks: {} });
    expect(document.body.textContent).toContain("Maria Lopez finished. Retry or Review");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Review" })).toBeTruthy();
  });
});
