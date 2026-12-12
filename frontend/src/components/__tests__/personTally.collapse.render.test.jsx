// @vitest-environment jsdom
// The tally strip in the compact layout: one headline line, the chips collapsed by default behind
// an "Engineers" toggle, open / closed remembered per user in this browser.
import React, { useState } from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PersonTally from "../internal/PersonTally.jsx";
import { uiPrefKey } from "@/lib/uiPrefs";
import { TALLY_OPEN_PREF } from "@/lib/personTally";

const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "person", scope: "project", itemKind: "rfi" };
const STATUS = {
  id: "nya-status", key: "nya:nya-status", name: "NYA status", type: "choice", scope: "project", itemKind: "rfi",
  options: [{ id: "o1", label: "Ready for PM review" }],
};
const ES = "aaaaaaaaaaaa";
const AZ = "bbbbbbbbbbbb";

const entry = (over) => ({ awaiting: 0, overdue: 0, answeredWaiting: 0, lead: 0, rfiIds: [], overdueIds: [], answeredIds: [], ...over });
const ANSWER = {
  groupTotal: 9,
  overdueBy: "acc",
  today: "2026-12-06",
  warnings: [],
  person: {
    column: { name: "Engr" },
    people: [
      entry({ key: "p1", label: "Ana Zhou (AZ)", initials: "AZ", status: "active", awaiting: 3, overdue: 1, lead: 2, rfiIds: ["r1", "r2", "r3"], overdueIds: ["r2"] }),
      entry({ key: "p2", label: "Eleanor Siow (ES)", initials: "ES", status: "inactive", awaiting: 1, lead: 1, rfiIds: ["r1"] }),
    ],
    unassigned: entry({ label: "Unassigned", awaiting: 2, rfiIds: ["r4", "r5"], answeredWaiting: 1, answeredIds: ["r9"] }),
    answeredWaiting: { count: 4, rfiIds: ["r6", "r7", "r8", "r9"] },
    overdue: { count: 1, rfiIds: ["r2"], daysLate: { r2: 5 }, oldestDays: 5 },
  },
  status: {
    column: { name: "NYA status" },
    options: [{ key: "s1", label: "Ready for PM review", retired: false, count: 4, rfiIds: ["r1", "r2", "r3", "r6"] }],
    noValue: { key: "none", label: "No status", count: 5, rfiIds: ["r4", "r5", "r7", "r8", "r9"] },
  },
};

function Harness({ api, columns = [ENGR, STATUS], onFilterSpy, viewId = "inc-3", refreshKey = 0, canChangeOverdueBy, userId = "u1" }) {
  const [filter, setFilter] = useState(null);
  return (
    <>
      <PersonTally
        api={api}
        projectId="p1"
        viewId={viewId}
        columns={columns}
        refreshKey={refreshKey}
        canChangeOverdueBy={canChangeOverdueBy}
        userId={userId}
        filter={filter}
        onFilter={(f) => {
          onFilterSpy?.(f);
          setFilter(f);
        }}
      />
      <output data-testid="shown">{filter ? filter.ids.join(",") : "all"}</output>
    </>
  );
}

const AZ_CHIP = "Ana Zhou (AZ): 3 awaiting, 1 overdue. Show these RFIs";
const makeApi = (answer = ANSWER) => ({ get: vi.fn(() => Promise.resolve(answer)) });
const toggle = () => screen.getByRole("button", { name: /^Engineers/ });

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("PersonTally collapsed by default", () => {
  it("shows the headline and a closed Engineers toggle; no chips, no status counts", async () => {
    render(<Harness api={makeApi()} />);
    await screen.findByText(/With NYA now: 9/);
    expect(screen.getByText("5 awaiting")).toBeTruthy();
    expect(screen.getByRole("button", { name: /^1 overdue \(past/ })).toBeTruthy();
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: AZ_CHIP })).toBeNull();
    expect(screen.queryByText(/Ready for PM review/)).toBeNull();
  });

  it("opening shows the chips and is remembered for this user", async () => {
    render(<Harness api={makeApi()} />);
    await screen.findByText(/With NYA now: 9/);
    fireEvent.click(toggle());
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: AZ_CHIP })).toBeTruthy();
    expect(window.localStorage.getItem(uiPrefKey("u1", TALLY_OPEN_PREF))).toBe("1");
    cleanup();
    render(<Harness api={makeApi()} />);
    await waitFor(() => expect(screen.getByRole("button", { name: AZ_CHIP })).toBeTruthy());
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    // another user in this browser: closed
    cleanup();
    render(<Harness api={makeApi()} userId="u2" />);
    await screen.findByText(/With NYA now: 9/);
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
  });

  it("closing again is remembered too", async () => {
    window.localStorage.setItem(uiPrefKey("u1", TALLY_OPEN_PREF), "1");
    render(<Harness api={makeApi()} />);
    await waitFor(() => expect(screen.getByRole("button", { name: AZ_CHIP })).toBeTruthy());
    fireEvent.click(toggle());
    expect(screen.queryByRole("button", { name: AZ_CHIP })).toBeNull();
    expect(window.localStorage.getItem(uiPrefKey("u1", TALLY_OPEN_PREF))).toBe("0");
  });

  it("a filter set while closed stays visible as its pill (the table says why it is shorter)", async () => {
    render(<Harness api={makeApi()} />);
    await screen.findByText(/With NYA now: 9/);
    fireEvent.click(screen.getByRole("button", { name: /^1 overdue \(past/ }));
    expect(within(screen.getByRole("region", { name: "Counts by engineer and status" })).getByRole("button", { name: /^Clear filter/ })).toBeTruthy();
    expect(screen.getByTestId("shown").textContent).toBe("r2");
  });
});
