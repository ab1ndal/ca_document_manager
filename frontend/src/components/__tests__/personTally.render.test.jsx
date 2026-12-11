// @vitest-environment jsdom
// The "Engr" tally strip (people-directory Task 9b): chips sorted as the server answers, a count
// filters (and the pill clears it), the answered sum apart, the Status line without a Person
// column, 202 "Preparing" retried, no ids on screen.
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

function Harness({ api, columns = [ENGR, STATUS], onFilterSpy, viewId = "inc-3", refreshKey = 0, canChangeOverdueBy }) {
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

// these tests read the chips: the strip opened (closed by default: personTally.collapse test)
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem(uiPrefKey(null, TALLY_OPEN_PREF), "1");
});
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
    expect(screen.getByText("(1 late)")).toBeTruthy();
    expect(screen.queryByText("1 overdue")).toBeNull();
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
    fireEvent.click(screen.getByRole("button", { name: "Ana Zhou (AZ): 1 late (overdue). Show these RFIs" }));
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

  describe("overdue summary", () => {
    it("headline names the total, awaiting and the overdue date with the oldest lateness", async () => {
      const { container } = render(<Harness api={makeApi()} />);
      await screen.findByRole("button", { name: AZ_CHIP });
      expect(container.textContent).toContain("With NYA now: 9 · 5 awaiting · 1 overdue (past Due (ACC), oldest 5 days)");
    });

    it("the headline names the other date when the project counts against NYA due", async () => {
      const { container } = render(<Harness api={makeApi({ ...ANSWER, overdueBy: "review_time" })} />);
      await screen.findByRole("button", { name: AZ_CHIP });
      expect(container.textContent).toContain("past NYA due (calculated)");
    });

    it("no overdue part at 0", async () => {
      const none = { ...ANSWER, person: { ...ANSWER.person, overdue: { count: 0, rfiIds: [], daysLate: {}, oldestDays: null } } };
      const { container } = render(<Harness api={makeApi(none)} />);
      await screen.findByRole("button", { name: /^Ana Zhou.*awaiting/ });
      expect(container.textContent).toContain("With NYA now: 9 · 5 awaiting");
      expect(container.textContent).not.toMatch(/ overdue \(past/);
      expect(screen.queryByRole("button", { name: /^\d+ overdue \(past / })).toBeNull();
    });

    it("Show overdue filters to the summary's RFIs with their days late", async () => {
      const spy = vi.fn();
      render(<Harness api={makeApi()} onFilterSpy={spy} />);
      fireEvent.click(await screen.findByRole("button", { name: /^\d+ overdue \(past / }));
      expect(spy).toHaveBeenCalledWith(
        expect.objectContaining({ key: "overdue", overdue: true, short: "overdue", ids: ["r2"], daysLate: { r2: 5 } })
      );
      expect(screen.getByText("Filtered: overdue (1)")).toBeTruthy();
    });

    it("a chip is one chip with its late part inside, filtering to that person's overdue RFIs", async () => {
      const spy = vi.fn();
      render(<Harness api={makeApi()} onFilterSpy={spy} />);
      const late = await screen.findByRole("button", { name: "Ana Zhou (AZ): 1 late (overdue). Show these RFIs" });
      const main = screen.getByRole("button", { name: AZ_CHIP });
      expect(main.textContent).toContain("3");
      expect(main.contains(late)).toBe(false);
      expect(late.textContent).toBe("(1 late)");
      expect(late.parentElement.contains(main)).toBe(true);
      fireEvent.click(late);
      expect(spy).toHaveBeenCalledWith(expect.objectContaining({ key: "p:p1", overdue: true, ids: ["r2"], daysLate: { r2: 5 } }));
    });

    it("the change link shows only with canChangeOverdueBy and overdue RFIs, beside the date name", async () => {
      const { unmount } = render(<Harness api={makeApi()} />);
      await screen.findByRole("button", { name: AZ_CHIP });
      expect(screen.queryByRole("link", { name: "change" })).toBeNull();
      unmount();
      const { container, unmount: u2 } = render(<Harness api={makeApi()} canChangeOverdueBy />);
      await screen.findByRole("button", { name: AZ_CHIP });
      const link = screen.getByRole("link", { name: "change" });
      expect(link.getAttribute("href")).toBe("?project=p1&page=setup#document-types");
      expect(link.className).toContain("ml-2"); // spaced from the headline text before it
      expect(link.previousElementSibling.textContent).toMatch(/overdue \(past/);
      u2();
      const none = { ...ANSWER, person: { ...ANSWER.person, overdue: { count: 0, rfiIds: [], daysLate: {}, oldestDays: null } } };
      render(<Harness api={makeApi(none)} canChangeOverdueBy />);
      await screen.findByRole("button", { name: /^Ana Zhou.*awaiting/ });
      expect(screen.queryByRole("link", { name: "change" })).toBeNull();
      expect(container).toBeTruthy();
    });

    it("the headline button's accessible name is its visible words", async () => {
      render(<Harness api={makeApi()} />);
      const b = await screen.findByRole("button", { name: /^\d+ overdue \(past / });
      expect(b.getAttribute("aria-label")).toBeNull();
    });

    it("a refresh with the same ids but new days late updates the filter's daysLate", async () => {
      const spy = vi.fn();
      const later = { ...ANSWER, person: { ...ANSWER.person, overdue: { ...ANSWER.person.overdue, daysLate: { r2: 6 }, oldestDays: 6 } } };
      const api = { get: vi.fn() };
      api.get.mockResolvedValueOnce(ANSWER).mockResolvedValue(later);
      const { rerender } = render(<Harness api={api} onFilterSpy={spy} refreshKey={0} />);
      fireEvent.click(await screen.findByRole("button", { name: /^\d+ overdue \(past / }));
      rerender(<Harness api={api} onFilterSpy={spy} refreshKey={1} />);
      await waitFor(() => expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ key: "overdue", ids: ["r2"], daysLate: { r2: 6 } })));
    });
  });
});
