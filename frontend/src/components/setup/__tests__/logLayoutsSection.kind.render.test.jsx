// @vitest-environment jsdom
// Setup -> Log formats on the submittal page: the kind's layouts only (?kind=submittal), the
// "Review days" number next to the Submittals log (1-90, saved with the formats, audited by the
// server), and the RFI page's requests unchanged.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import LogLayoutsSection from "../LogLayoutsSection.jsx";

afterEach(cleanup);

const SUB = { id: "inc3-submittals", name: "Submittals log", description: "UCSF's INC 3 Submittals log format" };

function stubApi({ enabled = true, days = 21 } = {}) {
  let state = { enabled, days };
  return {
    get: vi.fn(async (path) => {
      if (path === "/log-layouts?kind=submittal") return { layouts: [{ ...SUB, enabled: state.enabled }] };
      if (path === "/log-review-days?kind=submittal") return { reviewDays: { "inc3-submittals": state.days } };
      throw new Error(`unexpected GET ${path}`);
    }),
    put: vi.fn(async (path, body) => {
      if (path === "/log-layouts?kind=submittal") {
        state = { ...state, enabled: body.layouts.includes(SUB.id) };
        return { layouts: [{ ...SUB, enabled: state.enabled }] };
      }
      if (path === "/log-review-days?kind=submittal") {
        state = { ...state, days: body[SUB.id] };
        return { reviewDays: { [SUB.id]: state.days } };
      }
      throw new Error(`unexpected PUT ${path}`);
    }),
  };
}

describe("LogLayoutsSection for submittals", () => {
  it("lists the submittal layouts and their review days", async () => {
    const api = stubApi();
    render(<LogLayoutsSection api={api} kind="submittal" />);
    expect(await screen.findByRole("checkbox", { name: "Submittals log" })).toBeTruthy();
    const days = await screen.findByRole("spinbutton", { name: "Review days" });
    expect(days.value).toBe("21");
    expect(screen.getByText(/Due \(\+21 days\)/)).toBeTruthy();
  });

  it("saves changed review days with the formats", async () => {
    const api = stubApi();
    const onToast = vi.fn();
    render(<LogLayoutsSection api={api} kind="submittal" onToast={onToast} />);
    const days = await screen.findByRole("spinbutton", { name: "Review days" });
    fireEvent.change(days, { target: { value: "14" } });
    fireEvent.click(screen.getByRole("button", { name: "Save log formats" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/log-review-days?kind=submittal", { "inc3-submittals": 14 }, expect.anything()));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Log formats saved.", "success"));
    expect(screen.getByText(/Due \(\+14 days\)/)).toBeTruthy();
  });

  it("refuses review days outside 1-90", async () => {
    render(<LogLayoutsSection api={stubApi()} kind="submittal" />);
    const days = await screen.findByRole("spinbutton", { name: "Review days" });
    fireEvent.change(days, { target: { value: "91" } });
    expect(screen.getByText("Enter a whole number of days from 1 to 90.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save log formats" }).disabled).toBe(true);
  });
});
