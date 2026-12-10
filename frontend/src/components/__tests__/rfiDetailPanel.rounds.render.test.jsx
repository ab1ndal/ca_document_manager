// @vitest-environment jsdom
// A reopened RFI's panel (detail `rounds` + `focusRound`): the header names the round's row,
// responses are grouped by review round, "Open round N" opens another round's row (by its row
// key), a link's round switches once the rounds are known, and a later round offers "Copy empty
// NYA fields from round N" with Undo. An RFI without rounds reads as before.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import RFIDetailPanel from "../RFIDetailPanel.jsx";

afterEach(() => cleanup());

const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

const RFI = {
  id: "abc",
  customIdentifier: "4487.1",
  title: "NMA at grid 4",
  status: "answered",
  question: "Is an NMA required?",
  assignedTo: ["u1"],
  coReviewers: ["u2"],
  createdBy: "u3",
  dueDate: "2026-09-15",
  createdAt: "2026-08-20T17:00:00Z",
  responses: [
    { id: "r1", createdAt: "2026-08-26T17:00:00Z", text: "NMA required" },
    { id: "r2", createdAt: "2026-09-08T19:00:00Z", text: "No NMA required" },
  ],
};
const ROUNDS = [
  { round: 1, label: "4487.1", startedAt: null, endsAt: "2026-09-08T16:00:00Z", receivedByNyaAt: "2026-08-24T17:00:00Z", nyaPart: true, isCurrent: false },
  { round: 2, label: "4487.1 (reopened)", startedAt: "2026-09-08T16:00:00Z", endsAt: null, receivedByNyaAt: "2026-09-08T16:00:00Z", nyaPart: true, isCurrent: true },
];
const detail = (focusRound) => ({
  rfi: RFI,
  receivedByNyaAt: ROUNDS[focusRound - 1].receivedByNyaAt,
  respondedByNyaAt: focusRound === 1 ? "2026-08-26T17:00:00Z" : "2026-09-08T19:00:00Z",
  attachments: [],
  comments: [],
  activity: [],
  involvement: null,
  rounds: ROUNDS,
  focusRound,
});

async function open({ id, row, body = {}, nya = true }) {
  const api = { get: vi.fn(async () => detail(id === "abc" ? 1 : 2)), post: vi.fn() };
  render(
    <RFIDetailPanel open rfiId={id} row={row} list={[row]} api={api} onClose={() => {}} onNavigate={() => {}}
      lookups={{ people: PEOPLE }} nyaFields={nya ? <p>fields</p> : null} bodyProps={body} />
  );
  await flush();
  return api;
}

const PEOPLE = { u1: "Ann Assignee", u2: "Cole Reviewer", u3: "Cara Creator" };

const row2 = { id: "abc~2", rfiId: "abc", customIdentifier: "4487.1", round: 2, roundCount: 2, isCurrentRound: true };
const row1 = { id: "abc", rfiId: "abc", customIdentifier: "4487.1", round: 1, roundCount: 2, isCurrentRound: false };

describe("RFIDetailPanel review rounds", () => {
  it("names the round's row, groups responses by round, marks this row", async () => {
    await open({ id: "abc~2", row: row2 });
    expect(screen.getByText("RFI 4487.1 (reopened)")).toBeTruthy();
    const list = screen.getByRole("list", { name: "Review rounds" });
    const blocks = within(list).getAllByRole("listitem").filter((li) => li.parentElement === list);
    expect(blocks).toHaveLength(2);
    expect(within(blocks[0]).getByText(/Round 2/)).toBeTruthy();
    expect(within(blocks[0]).getByText("This row")).toBeTruthy();
    expect(within(blocks[0]).getByText("No NMA required")).toBeTruthy();
    expect(within(blocks[1]).getByText("NMA required")).toBeTruthy();
    expect(blocks[0].getAttribute("aria-current")).toBe("true");
  });

  it("an earlier round: badge, ACC due left blank with the reason; Open round 2 opens its row key", async () => {
    const onOpenRound = vi.fn();
    await open({ id: "abc", row: row1, body: { onOpenRound } });
    expect(screen.getByText("Earlier round")).toBeTruthy();
    expect(screen.getByText("Due (ACC)").parentElement.textContent).toMatch(/ACC keeps this only for the current round/);
    fireEvent.click(screen.getByRole("button", { name: "Open round 2" }));
    expect(onOpenRound).toHaveBeenCalledWith({ id: "abc~2", round: 2, rfiId: "abc" });
  });

  it("an earlier round blanks the people ACC keeps only for the current round, with the reason", async () => {
    await open({ id: "abc", row: row1 });
    const people = screen.getByText("Assigned to").closest("dl");
    for (const label of ["Assigned to", "Co-reviewers"]) {
      const dd = within(people).getByText(label).nextElementSibling;
      expect(dd.textContent).toMatch(/^—/);
      expect(dd.querySelector("[title]").getAttribute("title")).toBe("Earlier round: ACC keeps this only for the current round");
    }
    expect(screen.queryByText("Ann Assignee")).toBeNull();
    expect(screen.queryByText("Cole Reviewer")).toBeNull();
    expect(within(people).getByText("Cara Creator")).toBeTruthy();
  });

  it("the current round shows the current people", async () => {
    await open({ id: "abc~2", row: row2 });
    expect(screen.getByText("Ann Assignee")).toBeTruthy();
    expect(screen.getByText("Cole Reviewer")).toBeTruthy();
  });

  it("a link's round switches to that round's row once the rounds are known", async () => {
    const onOpenRound = vi.fn();
    await open({ id: "abc", row: { id: "abc", customIdentifier: "4487.1" }, body: { onOpenRound, wantRound: 2 } });
    expect(onOpenRound).toHaveBeenCalledWith({ id: "abc~2", round: 2, rfiId: "abc" });
  });

  it("a later round copies empty NYA fields from the earlier round, with Undo", async () => {
    const onToast = vi.fn();
    const onCarried = vi.fn();
    const carryApi = { post: vi.fn(async () => ({ copied: [{ column: "c1", version: 2 }], skippedFilled: 0, skippedLocked: 0, fromRound: 1 })) };
    await open({ id: "abc~2", row: row2, body: { carry: { api: carryApi, canEdit: true, viewId: "v1", onToast, onCarried } } });
    fireEvent.click(screen.getByRole("button", { name: "Copy empty NYA fields from round 1" }));
    await flush();
    expect(carryApi.post).toHaveBeenCalledTimes(1);
    expect(carryApi.post.mock.calls[0][0]).toMatch(/\/views\/v1\/internal-values\/carry-forward$/);
    expect(carryApi.post.mock.calls[0][1]).toEqual({ itemId: "abc~2" });
    expect(onCarried).toHaveBeenCalled();
    const [text, tone, opts] = onToast.mock.calls.at(-1);
    expect(text).toBe("Copied 1 NYA value from round 1.");
    expect(tone).toBe("success");
    expect(opts.action.label).toBe("Undo");
  });

  it("round 1 offers no copy", async () => {
    await open({ id: "abc", row: row1, body: { carry: { api: { post: vi.fn() }, canEdit: true, viewId: "v1" } } });
    expect(screen.queryByRole("button", { name: /Copy empty NYA fields/ })).toBeNull();
  });
});
