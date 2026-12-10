// @vitest-environment jsdom
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

afterEach(cleanup);
import NyaPartiesSection from "../NyaPartiesSection.jsx";
import NyaPartiesPreviewSheet, { APPLY_TIMEOUT_MS } from "../NyaPartiesPreviewSheet.jsx";
import { dayInWords, describeNyaError, todayIso } from "@/lib/nyaParties";

const NYA_ID = "273700666";
const USER_ID = "8XKQ2ZP4TNMA";
const STATE = {
  version: 1,
  saved: true,
  doc: { v: 1, picks: [{ kind: "company", id: NYA_ID, members: true }], people: { added: [], removed: [] }, names: {} },
  answersByPeople: false,
  connection: "NYA Team",
  picks: [{ key: `company:${NYA_ID}`, kind: "company", name: "NYA", members: true }],
  people: [{ key: USER_ID, name: "Ana Zhou", how: "Company in ACC: NYA", takenOutOn: null, until: null }],
  options: { groups: [{ key: "company:999", kind: "company", name: "HDR" }], people: [] },
  note: "ACC doesn't let this app read a company's full member list.",
};
const PREVIEW = {
  previewHash: "h1",
  version: 1,
  kinds: { rfi: { newlyMarked: 3, receivedChanged: 1, ruleUsesNya: true, examples: [{ number: "00123", title: "Beam" }], receivedExamples: [] } },
};

function apiWith(over = {}) {
  return {
    get: vi.fn(() => Promise.resolve(STATE)),
    post: vi.fn(() => Promise.resolve(PREVIEW)),
    put: vi.fn(() => Promise.resolve({ setting: STATE })),
    ...over,
  };
}

describe("NyaPartiesSection", () => {
  it("shows names and how people were found, never an id", async () => {
    const { container } = render(<NyaPartiesSection api={apiWith()} onToast={vi.fn()} />);
    expect(await screen.findByText("NYA")).toBeTruthy();
    expect(screen.getByText("Ana Zhou")).toBeTruthy();
    expect(screen.getByText("Company in ACC: NYA")).toBeTruthy();
    expect(screen.getByText("This project's ACC login: NYA Team (always counts)")).toBeTruthy();
    expect(container.textContent).not.toContain(NYA_ID);
    expect(container.textContent).not.toContain(USER_ID);
  });

  it("Review changes waits for a change once saved", async () => {
    render(<NyaPartiesSection api={apiWith()} onToast={vi.fn()} />);
    const btn = await screen.findByRole("button", { name: "Review changes" });
    expect(btn.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Take out" }));
    expect(screen.getByRole("button", { name: "Review changes" }).disabled).toBe(false);
  });
});

const PICK_ID = "PICK0001";
const HAND_ID = "HAND0002";
const MIXED = {
  ...STATE,
  doc: {
    ...STATE.doc,
    picks: [...STATE.doc.picks, { kind: "user", id: PICK_ID }],
    people: { added: [HAND_ID], removed: [] },
  },
  people: [
    ...STATE.people,
    { key: PICK_ID, name: "Bo Lee", how: "Picked", takenOutOn: null, until: null },
    { key: HAND_ID, name: "Cy Park", how: "Added by hand", takenOutOn: null, until: null },
  ],
};

async function takeOutAndReview(name) {
  const api = apiWith({ get: vi.fn(() => Promise.resolve(MIXED)) });
  render(<NyaPartiesSection api={api} onToast={vi.fn()} />);
  const row = (await screen.findByText(name)).closest("li");
  fireEvent.click(row.querySelector("button"));
  fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
  await waitFor(() => expect(api.post).toHaveBeenCalled());
  return { row, doc: api.post.mock.calls[0][1].doc };
}

describe("NyaPartiesSection take out", () => {
  it.each([
    ["a company member", "Ana Zhou", USER_ID],
    ["a user pick", "Bo Lee", PICK_ID],
    ["a person added by hand", "Cy Park", HAND_ID],
  ])("records a dated removal for %s and keeps them", async (_label, name, id) => {
    const { row, doc } = await takeOutAndReview(name);
    expect(doc.people.removed).toEqual([{ id, at: todayIso() }]);
    expect(doc.picks).toContainEqual({ kind: "user", id: PICK_ID });
    expect(doc.people.added).toEqual([HAND_ID]);
    expect(row.textContent).toContain(`Taken out ${dayInWords(todayIso())}`);
    expect(row.textContent).not.toContain(id);
  });

  it("drops a person added in this unsaved edit without a removal", async () => {
    const st = { ...STATE, options: { ...STATE.options, people: [{ key: "NEW00003", name: "Di New", company: "" }] } };
    const api = apiWith({ get: vi.fn(() => Promise.resolve(st)) });
    render(<NyaPartiesSection api={api} onToast={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Add a company, role or person"), { target: { value: "di" } });
    fireEvent.click(screen.getByRole("button", { name: /Di New/ }));
    const row = screen.getByText("Di New").closest("li");
    fireEvent.click(row.querySelector("button"));
    expect(screen.queryByText("Di New")).toBeNull();
    expect(screen.getByRole("button", { name: "Review changes" }).disabled).toBe(true);
  });

  it("Add back clears the removal", async () => {
    render(<NyaPartiesSection api={apiWith({ get: vi.fn(() => Promise.resolve(MIXED)) })} onToast={vi.fn()} />);
    const row = (await screen.findByText("Bo Lee")).closest("li");
    fireEvent.click(row.querySelector("button"));
    fireEvent.click(screen.getByRole("button", { name: "Add back" }));
    expect(screen.getByRole("button", { name: "Review changes" }).disabled).toBe(true);
  });
});

describe("NyaPartiesSection answers by any NYA person", () => {
  const LABEL = "Count answers by any NYA person as NYA's answer";

  it("off by default; turning it on sends answersByPeople and the preview says so", async () => {
    const api = apiWith();
    render(<NyaPartiesSection api={api} onToast={vi.fn()} />);
    const sw = await screen.findByRole("switch", { name: LABEL });
    expect(sw.getAttribute("aria-checked")).toBe("false");
    expect(
      screen.getByText(
        "Their responses in ACC set Responded by NYA and take a co-reviewer RFI out of With NYA now. Off: only the connected ACC account's answers count."
      )
    ).toBeTruthy();
    fireEvent.click(sw);
    expect(screen.getByRole("button", { name: "Review changes" }).disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1].doc.answersByPeople).toBe(true);
    expect(await screen.findByText("Answers by any NYA person will count")).toBeTruthy();
  });

  it("turning a saved on off drops the key; back on again is no change", async () => {
    // the server writes answersByPeople before confirmedHash: off then on must not read as a change
    const on = { ...STATE, doc: { ...STATE.doc, answersByPeople: true, confirmedHash: "h1" } };
    const api = apiWith({ get: vi.fn(() => Promise.resolve(on)) });
    render(<NyaPartiesSection api={api} onToast={vi.fn()} />);
    const sw = await screen.findByRole("switch", { name: LABEL });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(sw);
    fireEvent.click(sw);
    expect(screen.getByRole("button", { name: "Review changes" }).disabled).toBe(true);
    fireEvent.click(sw);
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect("answersByPeople" in api.post.mock.calls[0][1].doc).toBe(false);
    expect(await screen.findByText("Only the connected account's answers will count")).toBeTruthy();
  });
});

describe("nyaParties words", () => {
  it("names a day in words", () => {
    expect(dayInWords("2026-12-09")).toBe("Dec 9, 2026");
  });

  it("explains sync_running and moved_to_shared in plain words", () => {
    expect(describeNyaError({ body: { error: "sync_running" } })).toBe("A sync is running. Try again in a minute.");
    expect(describeNyaError({ body: { error: "moved_to_shared" } })).toMatch(/moved to "What counts as NYA"/);
  });
});

describe("NyaPartiesPreviewSheet", () => {
  it("applies with a 60 s timeout (the server's 45 s lock budget plus a margin)", async () => {
    const api = apiWith();
    render(<NyaPartiesPreviewSheet open onOpenChange={vi.fn()} api={api} doc={STATE.doc} version={1} onApplied={vi.fn()} />);
    await screen.findByText("Will start counting as NYA's: 3 RFIs");
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(APPLY_TIMEOUT_MS).toBe(60000);
    expect(api.put.mock.calls[0][2]).toEqual({ timeoutMs: 60000 });
  });

  it("shows a busy sync in words", async () => {
    const busy = Object.assign(new Error("busy"), { body: { error: "sync_running" } });
    const api = apiWith({ put: vi.fn(() => Promise.reject(busy)) });
    render(<NyaPartiesPreviewSheet open onOpenChange={vi.fn()} api={api} doc={STATE.doc} version={1} onApplied={vi.fn()} />);
    await screen.findByText("Will start counting as NYA's: 3 RFIs");
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("A sync is running. Try again in a minute.")).toBeTruthy();
  });

  it("Apply is disabled until the preview loaded, then sends its hash", async () => {
    let resolve;
    const api = apiWith({ post: vi.fn(() => new Promise((r) => (resolve = r))) });
    const onApplied = vi.fn();
    render(<NyaPartiesPreviewSheet open onOpenChange={vi.fn()} api={api} doc={STATE.doc} version={1} onApplied={onApplied} />);
    expect(screen.getByRole("button", { name: "Apply" }).disabled).toBe(true);
    resolve(PREVIEW);
    expect(await screen.findByText("Will start counting as NYA's: 3 RFIs")).toBeTruthy();
    expect(screen.getByText("RFI 00123")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1]).toMatchObject({ version: 1, previewHash: "h1" });
  });

  it("re-runs a stale preview", async () => {
    const stale = Object.assign(new Error("stale"), { body: { error: "preview_stale" } });
    const api = apiWith({ put: vi.fn(() => Promise.reject(stale)) });
    render(<NyaPartiesPreviewSheet open onOpenChange={vi.fn()} api={api} doc={STATE.doc} version={1} onApplied={vi.fn()} />);
    await screen.findByText("Will start counting as NYA's: 3 RFIs");
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
  });
});
