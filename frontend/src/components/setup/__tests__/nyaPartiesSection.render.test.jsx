// @vitest-environment jsdom
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

afterEach(cleanup);
import NyaPartiesSection from "../NyaPartiesSection.jsx";
import NyaPartiesPreviewSheet from "../NyaPartiesPreviewSheet.jsx";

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

describe("NyaPartiesPreviewSheet", () => {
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
