// @vitest-environment jsdom
// The "Engr" tally strip (people-directory Task 9b): chips sorted as the server answers, a count
// filters (and the pill clears it), the answered sum apart, the Status line without a Person
// column, 202 "Preparing" retried, no ids on screen.
import React, { useState } from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PersonTally from "../internal/PersonTally.jsx";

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
  },
  status: {
    column: { name: "NYA status" },
    options: [{ key: "s1", label: "Ready for PM review", retired: false, count: 4, rfiIds: ["r1", "r2", "r3", "r6"] }],
    noValue: { key: "none", label: "No status", count: 5, rfiIds: ["r4", "r5", "r7", "r8", "r9"] },
  },
};

function Harness({ api, columns = [ENGR, STATUS], onFilterSpy, viewId = "inc-3", refreshKey = 0 }) {
  const [filter, setFilter] = useState(null);
  return (
    <>
      <PersonTally
        api={api}
        projectId="p1"
        viewId={viewId}
        columns={columns}
        refreshKey={refreshKey}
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

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("PersonTally", () => {
  it("chips render sorted (the server's order), with overdue in words", async () => {
    const api = makeApi();
    render(<Harness api={api} />);
    const az = await screen.findByRole("button", { name: "Ana Zhou (AZ): 3 awaiting, 1 overdue. Show these RFIs" });
    const es = screen.getByRole("button", { name: "Eleanor Siow (ES) (inactive): 1 awaiting. Show these RFIs" });
    const un = screen.getByRole("button", { name: "Unassigned: 2 awaiting. Show these RFIs" });
    expect(az.compareDocumentPosition(es) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(es.compareDocumentPosition(un) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("1 overdue")).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/views/inc-3/column-tally?person=engr&status=nya-status", expect.anything());
  });

  it("a click filters the table and the pill clears it", async () => {
    render(<Harness api={makeApi()} />);
    const az = await screen.findByRole("button", { name: /^Ana Zhou \(AZ\): 3 awaiting/ });
    fireEvent.click(az);
    expect(screen.getByTestId("shown").textContent).toBe("r1,r2,r3");
    expect(az.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("Filtered: AZ (3)")).toBeTruthy();
    expect(screen.getByText("3 RFIs shown")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ana Zhou (AZ): 1 overdue. Show these RFIs" }));
    expect(screen.getByTestId("shown").textContent).toBe("r2");
    fireEvent.click(screen.getByRole("button", { name: "Clear filter Ana Zhou (AZ)" }));
    expect(screen.getByTestId("shown").textContent).toBe("all");
    expect(screen.queryByText(/^Filtered:/)).toBeNull();
  });

  it("the answered, waiting on others sum is apart from the workload chips", async () => {
    render(<Harness api={makeApi()} />);
    const answered = await screen.findByRole("button", { name: "+ 4 answered, waiting on others" });
    fireEvent.click(answered);
    expect(screen.getByTestId("shown").textContent).toBe("r6,r7,r8,r9");
    // never folded into a chip's number
    expect(screen.getByRole("button", { name: /^Unassigned: 2 awaiting/ })).toBeTruthy();
  });

  it("the status line renders without a Person column", async () => {
    const answer = { ...ANSWER, person: undefined };
    const api = makeApi(answer);
    render(<Harness api={api} columns={[STATUS]} />);
    const line = await screen.findByRole("button", { name: "Ready for PM review: 4. Show these RFIs" });
    expect(api.get).toHaveBeenCalledWith("/views/inc-3/column-tally?status=nya-status", expect.anything());
    expect(screen.getByText("NYA status:")).toBeTruthy();
    fireEvent.click(line);
    expect(screen.getByText("Filtered: Ready for PM review (4)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /awaiting/ })).toBeNull();
  });

  it("shows for anyone with the view (no permission gate) and names no ids", async () => {
    const { container } = render(<Harness api={makeApi()} />);
    await screen.findByRole("button", { name: AZ_CHIP });
    expect(container.textContent).not.toMatch(/aaaaaaaaaaaa|bbbbbbbbbbbb|o1|r\d/);
  });

  it("no Person or Choice column: nothing rendered, nothing read", () => {
    const api = makeApi();
    const { container } = render(<Harness api={api} columns={[{ ...ENGR, type: "text" }]} />);
    expect(within(container).queryByRole("region")).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
  });

  it("202 preparing: says so, then retries", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = { get: vi.fn().mockResolvedValueOnce({ preparing: true }).mockResolvedValue(ANSWER) };
      render(<Harness api={api} />);
      expect(await screen.findByText("Preparing the counts…")).toBeTruthy();
      await vi.advanceTimersByTimeAsync(2100);
      await waitFor(() => expect(screen.getByRole("button", { name: AZ_CHIP })).toBeTruthy());
      expect(api.get).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a failed read is loud with Retry", async () => {
    const api = { get: vi.fn().mockRejectedValueOnce(new Error("x")).mockResolvedValue(ANSWER) };
    render(<Harness api={api} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: AZ_CHIP })).toBeTruthy();
  });

  it("counts of the previous view are never shown; the filter of that view is dropped", async () => {
    let resolveNext;
    const api = { get: vi.fn(() => Promise.resolve(ANSWER)) };
    const { rerender } = render(<Harness api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: AZ_CHIP }));
    expect(screen.getByTestId("shown").textContent).toBe("r1,r2,r3");
    api.get.mockImplementation(() => new Promise((r) => (resolveNext = r)));
    rerender(<Harness api={api} viewId="inc-4" />);
    // the next view's counts are still on their way: no old chip, no old filter
    await waitFor(() => expect(screen.queryByRole("button", { name: AZ_CHIP })).toBeNull());
    expect(screen.getByTestId("shown").textContent).toBe("all");
    resolveNext(ANSWER);
    expect(await screen.findByRole("button", { name: AZ_CHIP })).toBeTruthy();
  });

  it("a failed refresh leaves no stale clickable chips", async () => {
    const api = { get: vi.fn(() => Promise.resolve(ANSWER)) };
    const { rerender } = render(<Harness api={api} />);
    await screen.findByRole("button", { name: AZ_CHIP });
    api.get.mockImplementation(() => Promise.reject(new Error("down")));
    rerender(<Harness api={api} refreshKey={1} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("button", { name: AZ_CHIP })).toBeNull();
  });

  it("a column the server refuses is dropped and the next one asked once", async () => {
    const OTHER = { ...ENGR, id: "engr2", key: "nya:engr2", name: "Engr 2" };
    const api = {
      get: vi.fn((path) =>
        path.includes("person=engr&")
          ? Promise.reject(Object.assign(new Error("400"), { status: 400, body: { error: "not_person_column" } }))
          : Promise.resolve(ANSWER)
      ),
    };
    render(<Harness api={api} columns={[ENGR, OTHER, STATUS]} />);
    expect(await screen.findByRole("button", { name: AZ_CHIP })).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/views/inc-3/column-tally?person=engr2&status=nya-status", expect.anything());
    expect(api.get).toHaveBeenCalledTimes(2);
  });
});
