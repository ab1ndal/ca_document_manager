// @vitest-environment jsdom
// RFI response numbers across projects (GET /api/admin/responses): columns and words, dashes
// with reasons (never 0%), not-available / pending / failed rows, links to the dashboard.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import FirmResponses from "../admin/FirmResponses.jsx";
import { describeResponseRow, readNumbersView, writeNumbersView } from "../../lib/admin.js";

const ROWS = {
  asOf: "2026-12-05T20:03:00+00:00", weeks: 26, building: false,
  projects: [
    { project: { id: "p1", name: "UCSF" }, pms: ["Jane Doe", "Sam Lee"], awaitingNya: 9, answeredWaitingOnOthers: 3, withNyaNow: 12,
      overdue: 3, dueToday: 1, oldestAgeDays: 14, onTime: { onTime: 34, late: 8, noDueDate: 5, rate: 0.81 }, medianDays: 4, responses: 38,
      received: 42, warnings: [], generatedAt: "2026-12-05T20:00:00+00:00", asOf: "2026-12-05T20:00:00+00:00", updating: false },
    { project: { id: "p2", name: "Lab" }, pms: [], awaitingNya: 0, answeredWaitingOnOthers: 0, overdue: 0, oldestAgeDays: null,
      onTime: { onTime: 0, late: 0, noDueDate: 0, rate: null }, medianDays: null, responses: 0, received: 0,
      asOf: "2026-12-05T19:00:00+00:00", updating: true },
    { project: { id: "p3", name: "Old" }, pms: [], notAvailable: "never_connected" },
    { project: { id: "p4", name: "New" }, pms: ["Ann"], pending: true },
    { project: { id: "p5", name: "Broken" }, pms: [], error: "build_failed" },
  ],
};

const makeApi = (get = () => Promise.resolve(ROWS)) => ({ get: vi.fn(get) });
afterEach(cleanup);

describe("FirmResponses", () => {
  it("shows the numbers with their words and links each project to its dashboard", async () => {
    const api = makeApi();
    render(<FirmResponses api={api} />);
    const link = await screen.findByRole("link", { name: "UCSF" });
    expect(link.getAttribute("href")).toBe("?project=p1&page=dashboard");
    expect(screen.getByText("+3 answered, waiting on others")).toBeTruthy();
    expect(screen.getByText("3 overdue")).toBeTruthy();
    expect(screen.getByText("14 business days")).toBeTruthy();
    expect(screen.getByText("81% · 34 of 42")).toBeTruthy();
    expect(screen.getByText("4 business days · from 38 responses")).toBeTruthy();
    expect(screen.getByText("42")).toBeTruthy();
    expect(screen.getByText("Jane Doe, Sam Lee")).toBeTruthy();
    expect(screen.getByText(/RFI numbers as of 12\/05\/2026/)).toBeTruthy();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it("null rates are a dash with the reason, never 0%", async () => {
    render(<FirmResponses api={makeApi()} />);
    expect(await screen.findByText("No answers with a due date in this period")).toBeTruthy();
    expect(screen.getByText("No responses in this period")).toBeTruthy();
    expect(screen.queryByText("0%")).toBeNull();
    expect(screen.getAllByText("No PM listed").length).toBeGreaterThan(0);
    expect(screen.getByText(/Updating/)).toBeTruthy();
  });

  it("not available, preparing and failed rows are worded, never blank", async () => {
    const api = makeApi();
    render(<FirmResponses api={api} />);
    expect(await screen.findByText("Not available: ACC never connected")).toBeTruthy();
    expect(screen.getByText(/Preparing: open the project's dashboard/)).toBeTruthy();
    expect(screen.getByText("Couldn't read")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });

  it("a failed load shows Retry", async () => {
    render(<FirmResponses api={makeApi(() => Promise.reject(new Error("x")))} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("helpers", () => {
  it("disconnected (onTime null) gives its own reason", () => {
    expect(describeResponseRow({ onTime: null, pms: [] }).onTimeReason).toMatch(/can't be counted/);
  });
  it("numbers view in the URL", () => {
    window.history.replaceState({}, "", "/?page=admin");
    writeNumbersView(true);
    expect(readNumbersView()).toBe(true);
    writeNumbersView(false);
    expect(window.location.search).toBe("?page=admin");
  });
});
