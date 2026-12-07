// @vitest-environment jsdom
// A toast's timer stops while it has the pointer or focus (WCAG 2.2.1, people-directory U19).
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import Toaster from "../Toaster.jsx";
import { RESUME_MIN_MS, TOAST_MS, useToast } from "@/hooks/useToast";

afterEach(cleanup);

describe("toast hold", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("a held toast stays; let go it runs on for what was left (at least the minimum)", () => {
    const { result } = renderHook(() => useToast());
    act(() => result.current.toast("Eleanor Siow marked inactive."));
    const id = result.current.toasts[0].id;
    act(() => vi.advanceTimersByTime(TOAST_MS - 500));
    act(() => result.current.holdToast(id, true));
    act(() => vi.advanceTimersByTime(TOAST_MS * 3));
    expect(result.current.toasts).toHaveLength(1);
    act(() => result.current.holdToast(id, false));
    act(() => vi.advanceTimersByTime(RESUME_MIN_MS - 10));
    expect(result.current.toasts).toHaveLength(1);
    act(() => vi.advanceTimersByTime(20));
    expect(result.current.toasts).toHaveLength(0);
  });

  it("Toaster holds on hover and focus, lets go when both left", () => {
    const onHold = vi.fn();
    const toasts = [{ id: 7, message: "Marked inactive.", kind: "success", action: { label: "Undo", onClick: () => {} } }];
    render(<Toaster toasts={toasts} onDismiss={() => {}} onHold={onHold} />);
    const box = screen.getByText("Marked inactive.").parentElement;
    fireEvent.mouseEnter(box);
    expect(onHold).toHaveBeenLastCalledWith(7, true);
    fireEvent.focusIn(screen.getByRole("button", { name: "Undo" }));
    expect(onHold).toHaveBeenLastCalledWith(7, true);
    fireEvent.mouseLeave(box); // focus is still inside: held
    expect(onHold).toHaveBeenLastCalledWith(7, true);
    fireEvent.focusOut(screen.getByRole("button", { name: "Undo" }), { relatedTarget: document.body });
    expect(onHold).toHaveBeenLastCalledWith(7, false);
  });
});
