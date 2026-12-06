// @vitest-environment jsdom
// The detail panel's NYA fields with cell locks and live values (plan 2026-12-06, Task 7):
// focus alone never reserves a cell, the first change does; a field someone else edits is
// read-only (never disabled) and says who; a teammate's value replaces a clean field but never a
// dirty draft; a held edit offers Retry / Keep theirs / Copy my text.
import React from "react";
import { describe, it, expect, vi, afterEach } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import InternalFields from "../internal/InternalFields.jsx";

afterEach(cleanup);

const REF = { id: "ref", key: "nya:ref", name: "Our ref", type: "text" };
const NOTES = { id: "notes", key: "nya:notes", name: "Addl Notes", type: "notes" };
const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});
const answer = (fields) => vi.fn(async () => ({ fields }));
const baseFields = [
  { key: "nya:ref", value: "R-1", version: 2, updatedBy: "Eleanor Siow" },
  { key: "nya:notes", value: "Short note", version: 1 },
];
const lockCalls = () => ({ begin: vi.fn(), end: vi.fn(), saveOptions: vi.fn(() => ({})) });

function mount(props = {}) {
  const all = {
    api: { get: answer(baseFields) },
    viewId: "v1",
    rfiId: "r1",
    columns: [REF],
    edits: {},
    canEdit: true,
    onSave: vi.fn(async () => ({ version: 3 })),
    onRetry: vi.fn(),
    onDiscard: vi.fn(),
    ...props,
  };
  const utils = render(<InternalFields {...all} />);
  const rerender = (next) => {
    Object.assign(all, next);
    utils.rerender(<InternalFields {...all} />);
  };
  return { ...utils, rerender, props: all };
}

describe("NYA fields and cell locks", () => {
  it("focus alone doesn't reserve; the first change does, once; back to clean frees it", async () => {
    const cellLock = lockCalls();
    mount({ cellLock, row: { id: "r1" } });
    await flush();
    const input = screen.getByLabelText("Our ref");
    fireEvent.focus(input);
    fireEvent.blur(input);
    expect(cellLock.begin).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: "R-12" } });
    fireEvent.change(input, { target: { value: "R-123" } });
    expect(cellLock.begin).toHaveBeenCalledTimes(1);
    const arg = cellLock.begin.mock.calls[0][0];
    expect(arg.column).toBe(REF);
    expect(arg.row.id).toBe("r1");
    expect(arg.readEditorValue()).toBe("R-123");
    fireEvent.change(input, { target: { value: "R-1" } });
    expect(cellLock.end).toHaveBeenCalledTimes(1);
  });

  it("Save sends the reservation with the save", async () => {
    const cellLock = lockCalls();
    cellLock.saveOptions.mockReturnValue({ lease: "L", session: "S" });
    const { props } = mount({ cellLock, row: { id: "r1" } });
    await flush();
    fireEvent.change(screen.getByLabelText("Our ref"), { target: { value: "R-9" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(props.onSave).toHaveBeenCalledWith(REF, "R-9", 2, "R-1", { lease: "L", session: "S" });
  });

  it("a save that settles after another field opened ends only its own reservation", async () => {
    const cellLock = lockCalls();
    cellLock.begin.mockImplementation((arg) => ({ editor: arg.column.key }));
    let finishSave;
    const onSave = vi.fn(() => new Promise((r) => (finishSave = r)));
    mount({ cellLock, row: { id: "r1" }, columns: [REF, NOTES], onSave });
    await flush();
    fireEvent.change(screen.getByLabelText("Our ref"), { target: { value: "R-9" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    fireEvent.change(screen.getByLabelText("Addl Notes"), { target: { value: "typing" } });
    expect(cellLock.begin).toHaveBeenCalledTimes(2);
    await act(async () => {
      finishSave({ version: 3 });
    });
    await flush();
    expect(cellLock.end).toHaveBeenCalledTimes(1);
    expect(cellLock.end).toHaveBeenCalledWith({ editor: "nya:ref" });
  });

  it("the edit countdown is said inside the panel (the modal hides the table's status line)", async () => {
    const { rerender, container } = mount({ cellLock: lockCalls(), row: { id: "r1" } });
    await flush();
    const status = container.querySelector("[data-panel-status]");
    expect(status.getAttribute("role")).toBe("status");
    rerender({ announcement: { text: "Saving in 10 seconds", at: Date.now() + 1 } });
    expect(status.textContent).toBe("Saving in 10 seconds");
  });

  it("a field someone else edits is read-only with the reason, never disabled", async () => {
    const locks = { "r1|nya:ref": { itemId: "r1", columnId: "ref", key: "nya:ref", name: "Maria Lopez", you: false, expiresAt: Date.now() + 60000 } };
    mount({ locks, cellLock: lockCalls(), row: { id: "r1" } });
    await flush();
    const input = screen.getByLabelText("Our ref");
    expect(input.readOnly).toBe(true);
    expect(input.disabled).toBe(false);
    const line = document.getElementById(input.getAttribute("aria-describedby"));
    expect(line.textContent).toContain("Maria Lopez is editing");
  });

  it("take over from the line's button", async () => {
    const locks = { "r1|nya:ref": { itemId: "r1", columnId: "ref", key: "nya:ref", name: "Maria Lopez", you: false, expiresAt: Date.now() + 60000 } };
    const onTakeOver = vi.fn(async () => true);
    mount({ locks, cellLock: lockCalls(), row: { id: "r1" }, canTakeOver: true, onTakeOver });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Take over editing" }));
    expect((await screen.findByRole("alertdialog")).textContent).toContain("Take over from Maria Lopez?");
    fireEvent.click(screen.getByRole("button", { name: "Take over" }));
    await flush();
    expect(onTakeOver).toHaveBeenCalledWith(expect.objectContaining({ id: "r1" }), REF);
  });

  it("a teammate's value replaces a clean field", async () => {
    const { rerender } = mount({ cellLock: lockCalls(), row: { id: "r1", _internal: { "nya:ref": 2 } } });
    await flush();
    rerender({
      row: { id: "r1", "nya:ref": "R-5", _internal: { "nya:ref": 3 } },
      lastChange: { "r1|nya:ref": { updatedBy: "Alex Chen", updatedAt: null } },
    });
    expect(screen.getByLabelText("Our ref").value).toBe("R-5");
    expect(screen.getByText(/Changed by Alex Chen/)).toBeTruthy();
  });

  it("…but never a dirty draft: it says so and the save keeps the old base (conflict review)", async () => {
    const cellLock = lockCalls();
    const { rerender, props } = mount({ cellLock, row: { id: "r1", _internal: { "nya:ref": 2 } } });
    await flush();
    fireEvent.change(screen.getByLabelText("Our ref"), { target: { value: "mine" } });
    rerender({
      row: { id: "r1", "nya:ref": "theirs", _internal: { "nya:ref": 3 } },
      lastChange: { "r1|nya:ref": { updatedBy: "Alex Chen", updatedAt: null } },
    });
    expect(screen.getByLabelText("Our ref").value).toBe("mine");
    expect(screen.getByText("Changed by Alex Chen. Your text is kept")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(props.onSave.mock.calls[0].slice(0, 4)).toEqual([REF, "mine", 2, "R-1"]);
  });

  it("a shortened Notes value from a teammate re-reads the whole text", async () => {
    const get = vi.fn()
      .mockResolvedValueOnce({ fields: baseFields })
      .mockResolvedValueOnce({ fields: [{ key: "nya:notes", value: "Whole new note", version: 4 }] });
    const { rerender } = mount({ api: { get }, columns: [NOTES], cellLock: lockCalls(), row: { id: "r1" } });
    await flush();
    rerender({ row: { id: "r1", "nya:notes": "Whole ne", _internal: { "nya:notes": 4 }, _internalTrunc: ["nya:notes"] } });
    await flush();
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText("Addl Notes").value).toBe("Whole new note");
  });

  it.each([
    ["locked", "Not saved"],
    ["taken_over", "Your change wasn't saved"],
  ])("a held edit (%s) offers Retry, Keep theirs and Copy my text", async (reason, words) => {
    const edits = { "r1|nya:ref": { rfiId: "r1", key: "nya:ref", value: "typed", status: "held", reason, by: "Maria Lopez" } };
    const locks = { "r1|nya:ref": { itemId: "r1", columnId: "ref", key: "nya:ref", name: "Maria Lopez", you: false, expiresAt: Date.now() + 60000 } };
    const { props } = mount({ edits, locks, cellLock: lockCalls(), row: { id: "r1" } });
    await flush();
    expect(document.body.textContent).toContain(words);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(props.onRetry).toHaveBeenCalledWith(REF);
    fireEvent.click(screen.getByRole("button", { name: "Keep theirs" }));
    expect(props.onDiscard).toHaveBeenCalledWith(REF);
    expect(screen.getByRole("button", { name: "Copy my text" })).toBeTruthy();
  });

  it("a held edit whose holder finished says so", async () => {
    const edits = { "r1|nya:ref": { rfiId: "r1", key: "nya:ref", value: "typed", status: "held", reason: "locked", by: "Maria Lopez" } };
    mount({ edits, locks: {}, cellLock: lockCalls(), row: { id: "r1" } });
    await flush();
    expect(document.body.textContent).toContain("Maria Lopez finished. Retry or Review");
  });
});
