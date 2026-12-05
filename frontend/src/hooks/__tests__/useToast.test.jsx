// @vitest-environment jsdom
// useToast with fake timers: stacking, de-duplication, the 4-toast cap, dismissal timings
// (fixed and by kind) and the initial notice.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import {
  useToast,
  toastMsByKind,
  TOAST_MS,
  ERROR_TOAST_MS,
  ACTION_TOAST_MS,
} from "../useToast.js";

const messages = (r) => r.current.toasts.map((t) => t.message);

describe("useToast", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("stacks toasts, replaces an equal message and keeps the newest four", () => {
    const { result } = renderHook(() => useToast());
    expect(result.current.toasts).toEqual([]);
    act(() => {
      for (const m of ["a", "b", "c", "a", "d", "e"]) result.current.toast(m);
    });
    expect(messages(result)).toEqual(["c", "a", "d", "e"]);
    expect(result.current.toasts.every((t) => t.kind === "info")).toBe(true);
    expect(new Set(result.current.toasts.map((t) => t.id)).size).toBe(4);
  });

  it("dismisses after TOAST_MS by default, whatever the kind, and on demand", () => {
    const { result } = renderHook(() => useToast());
    act(() => {
      result.current.toast("saved", "success");
      result.current.toast("failed", "error");
    });
    act(() => vi.advanceTimersByTime(TOAST_MS - 1));
    expect(messages(result)).toEqual(["saved", "failed"]);
    act(() => result.current.dismissToast(result.current.toasts[0].id));
    expect(messages(result)).toEqual(["failed"]);
    act(() => vi.advanceTimersByTime(1));
    expect(result.current.toasts).toEqual([]);
  });

  it("toastMsByKind keeps errors and action toasts longer", () => {
    const { result } = renderHook(() => useToast({ durationMs: toastMsByKind }));
    const action = { label: "Undo", onClick: () => {} };
    act(() => {
      result.current.toast("info");
      result.current.toast("undo", "success", { action });
      result.current.toast("err", "error");
    });
    expect(result.current.toasts[1].action).toBe(action);
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(messages(result)).toEqual(["undo", "err"]);
    act(() => vi.advanceTimersByTime(ACTION_TOAST_MS - TOAST_MS));
    expect(messages(result)).toEqual(["err"]);
    act(() => vi.advanceTimersByTime(ERROR_TOAST_MS - ACTION_TOAST_MS));
    expect(result.current.toasts).toEqual([]);
  });

  it("shows the initial notice from the first render for TOAST_MS", () => {
    const initialNotice = { message: "Connected", kind: "success" };
    const { result } = renderHook(() => useToast({ initialNotice }));
    expect(result.current.toasts).toEqual([{ id: 1, message: "Connected", kind: "success" }]);
    act(() => result.current.toast("next"));
    expect(result.current.toasts[1].id).not.toBe(1);
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(result.current.toasts).toEqual([]);
  });

  it("keeps toast and dismissToast stable across renders", () => {
    const { result, rerender } = renderHook(() => useToast({ durationMs: toastMsByKind }));
    const { toast, dismissToast } = result.current;
    rerender();
    expect(result.current.toast).toBe(toast);
    expect(result.current.dismissToast).toBe(dismissToast);
  });
});
