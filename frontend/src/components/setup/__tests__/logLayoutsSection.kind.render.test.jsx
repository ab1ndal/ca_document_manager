// @vitest-environment jsdom
// Setup -> Log formats on the submittal page: the kind's layouts only (?kind=submittal). The
// Submittals log's due dates come from the project's NYA review time (Document types, business
// days), so the old "Review days" input is replaced by a line saying so; nothing reads or writes
// /log-review-days any more.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import LogLayoutsSection from "../LogLayoutsSection.jsx";

afterEach(cleanup);

const SUB = { id: "inc3-submittals", name: "Submittals log", description: "UCSF's INC 3 Submittals log format" };
const NOTE = "Due dates use the project's NYA review time (Document types).";

function stubApi({ enabled = true } = {}) {
  let state = { enabled };
  return {
    get: vi.fn(async (path) => {
      if (path === "/log-layouts?kind=submittal") return { layouts: [{ ...SUB, enabled: state.enabled }] };
      throw new Error(`unexpected GET ${path}`);
    }),
    put: vi.fn(async (path, body) => {
      if (path === "/log-layouts?kind=submittal") {
        state = { ...state, enabled: body.layouts.includes(SUB.id) };
        return { layouts: [{ ...SUB, enabled: state.enabled }] };
      }
      throw new Error(`unexpected PUT ${path}`);
    }),
  };
}

describe("LogLayoutsSection for submittals", () => {
  it("lists the submittal layouts with the NYA review time line, no review-days input", async () => {
    const api = stubApi();
    render(<LogLayoutsSection api={api} kind="submittal" />);
    expect(await screen.findByRole("checkbox", { name: "Submittals log" })).toBeTruthy();
    expect(screen.getByText(NOTE)).toBeTruthy();
    expect(screen.queryByRole("spinbutton")).toBeNull();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it("saves the formats only", async () => {
    const api = stubApi();
    const onToast = vi.fn();
    render(<LogLayoutsSection api={api} kind="submittal" onToast={onToast} />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Submittals log" }));
    fireEvent.click(screen.getByRole("button", { name: "Save log formats" }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Log formats saved.", "success"));
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.put.mock.calls[0][0]).toBe("/log-layouts?kind=submittal");
  });

  it("the RFI page has no such line", async () => {
    const api = {
      get: vi.fn(async () => ({ layouts: [{ id: "inc3-log", name: "INC 3 log", enabled: true }] })),
      put: vi.fn(),
    };
    render(<LogLayoutsSection api={api} />);
    expect(await screen.findByRole("checkbox", { name: "INC 3 log" })).toBeTruthy();
    expect(screen.queryByText(NOTE)).toBeNull();
  });
});
