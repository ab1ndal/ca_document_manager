// @vitest-environment jsdom
// Setup -> Delete project: the dialog says what stops; Delete fires only after a 2 s hold
// (pointer or Space / Enter), an early release cancels; a failure is loud and retryable.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import DeleteProjectSection from "../DeleteProjectSection.jsx";
import HoldToConfirmButton from "../HoldToConfirmButton.jsx";
import { HOLD_MS, HOLD_WORDS } from "@/lib/holdToConfirm";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const holdButton = () => screen.getByRole("button", { name: /hold to delete/i });
const live = () => screen.getByRole("status");

describe("HoldToConfirmButton", () => {
  it("fires after a full pointer hold, with live words", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    const btn = holdButton();
    expect(btn.getAttribute("aria-describedby")).toBeTruthy();
    expect(document.getElementById(btn.getAttribute("aria-describedby")).textContent).toBe(HOLD_WORDS.hint);
    fireEvent.pointerDown(btn, { button: 0, pointerId: 1 });
    expect(btn.dataset.holding).toBe("true");
    expect(live().textContent).toBe(HOLD_WORDS.holding);
    act(() => vi.advanceTimersByTime(HOLD_MS - 1));
    expect(onConfirm).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(live().textContent).toBe(HOLD_WORDS.done);
    fireEvent.pointerUp(btn, { pointerId: 1 });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("cancels on an early release (pointer up)", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    act(() => vi.advanceTimersByTime(1500));
    fireEvent.pointerUp(holdButton(), { pointerId: 1 });
    act(() => vi.advanceTimersByTime(5000));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(live().textContent).toBe(HOLD_WORDS.released);
    expect(holdButton().dataset.holding).toBeUndefined();
  });

  it("holds with Space or Enter; key up early cancels; key repeat does not restart", () => {
    for (const key of [" ", "Enter"]) {
      const onConfirm = vi.fn();
      render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
      const btn = holdButton();
      fireEvent.keyDown(btn, { key });
      act(() => vi.advanceTimersByTime(1000));
      fireEvent.keyUp(btn, { key });
      act(() => vi.advanceTimersByTime(3000));
      expect(onConfirm).not.toHaveBeenCalled();
      fireEvent.keyDown(btn, { key });
      act(() => vi.advanceTimersByTime(1000));
      fireEvent.keyDown(btn, { key, repeat: true });
      act(() => vi.advanceTimersByTime(1000));
      expect(onConfirm).toHaveBeenCalledTimes(1);
      cleanup();
    }
  });

  it("a plain click or a right button never fires; disabled never starts", () => {
    const onConfirm = vi.fn();
    const { rerender } = render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.click(holdButton());
    expect(live().textContent).toBe(HOLD_WORDS.hint);
    fireEvent.pointerDown(holdButton(), { button: 2, pointerId: 1 });
    act(() => vi.advanceTimersByTime(HOLD_MS * 2));
    rerender(<HoldToConfirmButton onConfirm={onConfirm} disabled>Hold to delete</HoldToConfirmButton>);
    fireEvent.keyDown(holdButton(), { key: "Enter" });
    act(() => vi.advanceTimersByTime(HOLD_MS * 2));
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("Tab away (blur) while holding cancels", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.keyDown(holdButton(), { key: "Enter" });
    fireEvent.blur(holdButton());
    act(() => vi.advanceTimersByTime(HOLD_MS * 2));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(live().textContent).toBe(HOLD_WORDS.released);
  });

  it("a key let go anywhere while holding cancels", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.keyDown(holdButton(), { key: " " });
    fireEvent.keyUp(document.body, { key: " " });
    act(() => vi.advanceTimersByTime(HOLD_MS * 2));
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("the pointer leaving the button cancels", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    fireEvent.pointerLeave(holdButton(), { pointerId: 1 });
    act(() => vi.advanceTimersByTime(HOLD_MS * 2));
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("a click (also an assistive technology's, detail 0) offers the other way; disabled stays focusable", () => {
    const onConfirm = vi.fn();
    const onClickInstead = vi.fn();
    const { rerender } = render(
      <HoldToConfirmButton onConfirm={onConfirm} onClickInstead={onClickInstead}>Hold to delete</HoldToConfirmButton>
    );
    fireEvent.click(holdButton(), { detail: 0 });
    expect(onClickInstead).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
    rerender(
      <HoldToConfirmButton onConfirm={onConfirm} onClickInstead={onClickInstead} disabled>Hold to delete</HoldToConfirmButton>
    );
    expect(holdButton().disabled).toBe(false);
    expect(holdButton().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(holdButton());
    expect(onClickInstead).toHaveBeenCalledTimes(1);
  });

  it("losing the window cancels the hold", () => {
    const onConfirm = vi.fn();
    render(<HoldToConfirmButton onConfirm={onConfirm}>Hold to delete</HoldToConfirmButton>);
    fireEvent.keyDown(holdButton(), { key: "Enter" });
    act(() => {
      window.dispatchEvent(new Event("blur"));
      vi.advanceTimersByTime(HOLD_MS * 2);
    });
    expect(onConfirm).not.toHaveBeenCalled();
  });
});

describe("DeleteProjectSection", () => {
  const project = { id: "ucsf-1", name: "UCSF Parnassus" };

  const openDialog = () => fireEvent.click(screen.getByRole("button", { name: "Delete project…" }));

  it("the dialog names the project and what stops", () => {
    render(<DeleteProjectSection api={{ del: vi.fn() }} project={project} />);
    openDialog();
    const dialog = screen.getByRole("dialog");
    expect(screen.getByRole("heading", { name: "Delete UCSF Parnassus?" })).toBeTruthy();
    const text = dialog.textContent;
    for (const words of ["Syncing with ACC stops (a sync already running stops at its next step).", "views, dashboard and exports", "Links and bookmarks", "Admins included", "data stays in the database"]) {
      expect(text).toContain(words);
    }
    expect(text).not.toContain("ucsf-1");
  });

  it("deletes after the hold, then calls onDeleted", async () => {
    const api = { del: vi.fn(async () => ({ deleted: true })) };
    const onDeleted = vi.fn();
    render(<DeleteProjectSection api={api} project={project} onDeleted={onDeleted} />);
    openDialog();
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    expect(api.del).toHaveBeenCalledWith("", expect.objectContaining({ timeoutMs: expect.any(Number) }));
    expect(onDeleted).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Cancel closes without deleting", () => {
    const api = { del: vi.fn() };
    render(<DeleteProjectSection api={api} project={project} />);
    openDialog();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.del).not.toHaveBeenCalled();
  });

  it("a failed delete says so and allows another hold", async () => {
    const api = { del: vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({ deleted: true }) };
    const onDeleted = vi.fn();
    render(<DeleteProjectSection api={api} project={project} onDeleted={onDeleted} />);
    openDialog();
    fireEvent.keyDown(holdButton(), { key: "Enter" });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    fireEvent.keyUp(holdButton(), { key: "Enter" });
    expect(screen.getByText(/wasn't deleted/)).toBeTruthy();
    expect(onDeleted).not.toHaveBeenCalled();
    fireEvent.keyDown(holdButton(), { key: "Enter" });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    expect(api.del).toHaveBeenCalledTimes(2);
    expect(onDeleted).toHaveBeenCalledTimes(1);
  });

  it("a 404 (deleted already) counts as deleted", async () => {
    const gone = Object.assign(new Error("not found"), { status: 404, body: { error: "not_found" } });
    const api = { del: vi.fn().mockRejectedValue(gone) };
    const onDeleted = vi.fn();
    render(<DeleteProjectSection api={api} project={project} onDeleted={onDeleted} />);
    openDialog();
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    expect(onDeleted).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/wasn't deleted/)).toBeNull();
  });

  it("a 404 without a body (no such route) is a failure", async () => {
    const missing = Object.assign(new Error("not found"), { status: 404, body: {} });
    const api = { del: vi.fn().mockRejectedValue(missing) };
    const onDeleted = vi.fn();
    render(<DeleteProjectSection api={api} project={project} onDeleted={onDeleted} />);
    openDialog();
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    expect(onDeleted).not.toHaveBeenCalled();
    const alert = screen.getByText(/wasn't deleted/);
    expect(alert.closest("[tabindex='-1']")).toBe(document.activeElement);
  });

  it("can't hold: a click offers typing the name, then a plain Delete deletes", async () => {
    const api = { del: vi.fn(async () => ({ deleted: true })) };
    const onDeleted = vi.fn();
    render(<DeleteProjectSection api={api} project={project} onDeleted={onDeleted} />);
    openDialog();
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(holdButton(), { detail: 0 });
    const input = screen.getByLabelText(/type UCSF Parnassus to delete it/i);
    const del = screen.getByRole("button", { name: "Delete project" });
    expect(del.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(del);
    expect(api.del).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: "UCSF" } });
    fireEvent.click(del);
    expect(api.del).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: "UCSF Parnassus" } });
    expect(del.getAttribute("aria-disabled")).toBeNull();
    await act(async () => {
      fireEvent.click(del);
    });
    expect(api.del).toHaveBeenCalledTimes(1);
    expect(onDeleted).toHaveBeenCalledTimes(1);
  });

  it("while deleting, Cancel and the hold button stay focusable (aria-disabled)", async () => {
    let finish;
    const api = { del: vi.fn(() => new Promise((r) => (finish = r))) };
    render(<DeleteProjectSection api={api} project={project} />);
    openDialog();
    fireEvent.pointerDown(holdButton(), { button: 0, pointerId: 1 });
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    const cancel = screen.getByRole("button", { name: "Cancel" });
    expect(cancel.disabled).toBe(false);
    expect(cancel.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(cancel);
    expect(screen.getByRole("dialog")).toBeTruthy();
    const deleting = screen.getByRole("button", { name: /deleting/i });
    expect(deleting.getAttribute("aria-disabled")).toBe("true");
    await act(async () => finish({ deleted: true }));
  });
});
