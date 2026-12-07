// @vitest-environment jsdom
// Setup -> Log formats: lists layouts by name and description (no ids), saves the ticked ids,
// warns before turning one off, loud load / save failures.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import LogLayoutsSection from "../LogLayoutsSection.jsx";
import { OFF_WARNING, SAVE_FAILED, LOAD_FAILED } from "@/lib/logLayouts";

afterEach(cleanup);

const layout = (enabled) => ({ id: "inc3-log", name: "INC 3 log", description: "UCSF's INC 3 RFI log format", enabled });

function stubApi(enabled, { putFails = false, getFails = false } = {}) {
  return {
    get: vi.fn(async (path) => {
      if (path !== "/log-layouts") throw new Error(`unexpected GET ${path}`);
      if (getFails) throw new Error("boom");
      return { layouts: [layout(enabled)] };
    }),
    put: vi.fn(async (path, body) => {
      if (putFails) throw new Error("boom");
      return { layouts: [layout(body.layouts.includes("inc3-log"))] };
    }),
  };
}

describe("LogLayoutsSection", () => {
  it("lists layouts with name and description, never the id", async () => {
    render(<LogLayoutsSection api={stubApi(false)} />);
    const box = await screen.findByRole("checkbox", { name: "INC 3 log" });
    expect(box.checked).toBe(false);
    expect(screen.getByText("UCSF's INC 3 RFI log format")).toBeTruthy();
    expect(screen.getByText(/Turns on Export for INC 3 log/)).toBeTruthy();
    expect(document.body.textContent).not.toContain("inc3-log");
    expect(screen.getByRole("button", { name: "Save log formats" }).disabled).toBe(true);
  });

  it("saves the ticked ids", async () => {
    const api = stubApi(false);
    const onToast = vi.fn();
    render(<LogLayoutsSection api={api} onToast={onToast} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "INC 3 log" }));
    expect(screen.queryByText(OFF_WARNING)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save log formats" }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Log formats saved.", "success"));
    expect(api.put).toHaveBeenCalledWith("/log-layouts", { layouts: ["inc3-log"] }, expect.anything());
    expect(screen.getByRole("checkbox", { name: "INC 3 log" }).checked).toBe(true);
  });

  it("warns before turning one off and saves an empty list", async () => {
    const api = stubApi(true);
    render(<LogLayoutsSection api={api} onToast={vi.fn()} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "INC 3 log" }));
    expect(screen.getByText(OFF_WARNING)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save log formats" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/log-layouts", { layouts: [] }, expect.anything()));
  });

  it("a failed save toasts with Retry; a failed load says so with Try again", async () => {
    const onToast = vi.fn();
    render(<LogLayoutsSection api={stubApi(false, { putFails: true })} onToast={onToast} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "INC 3 log" }));
    fireEvent.click(screen.getByRole("button", { name: "Save log formats" }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith(SAVE_FAILED, "error", expect.objectContaining({ action: expect.objectContaining({ label: "Retry" }) })));
    cleanup();
    render(<LogLayoutsSection api={stubApi(false, { getFails: true })} />);
    expect((await screen.findByRole("alert")).textContent).toContain(LOAD_FAILED);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});
