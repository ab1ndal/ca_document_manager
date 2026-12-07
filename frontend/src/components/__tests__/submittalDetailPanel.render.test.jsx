// @vitest-environment jsdom
// The submittal detail panel (shared shell + submittal body): review rounds newest first with the
// NYA reviewer marked in words, files grouped by category and revision under headings, the
// refused-download words, Accept / Previous / Next / NYA fields through the shell, and no ids.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ApiError } from "@/lib/api";
import SubmittalDetailPanel from "../SubmittalDetailPanel.jsx";
import { ItemKindProvider } from "@/hooks/useItemKind";

afterEach(cleanup);

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-/i;
const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

const ROW = {
  id: "8d0f7a1c-1111-4222-8333-944455556666",
  number: "033100-01",
  title: "Concrete mix design",
  state: "In review",
  revision: 1,
  specSection: "033100",
  specTitle: "Cast-in-place concrete",
  ballInCourt: [{ name: "Jane Doe", isNya: true }],
  reviewers: [{ name: "Jane Doe", isNya: true, response: null, open: true }],
  receivedByNyaAt: "2026-11-02T17:00:00Z",
  respondedByNyaAt: null,
  daysHeld: 5,
  nyaDueDate: "2026-11-20",
  attachmentsCount: 3,
};

const DETAIL = {
  submittal: { ...ROW, manager: "Raj Patel", package: "P-1", type: "Shop drawings" },
  statusLabel: "Open - In Review",
  hasDetail: true,
  revisions: [
    {
      number: 0, response: "Revise and resubmit", receivedFromSubmitter: "2026-10-01T17:00:00Z", returnedAt: "2026-10-10T17:00:00Z",
      steps: [{ number: 1, status: "Completed", startedAt: "2026-10-02T17:00:00Z", completedAt: "2026-10-09T17:00:00Z", tasks: [
        { name: "Unnamed company 1", isNya: false, status: "Completed", response: "Revise and resubmit", comment: "See markups", respondedAt: "2026-10-09T17:00:00Z", dueDate: null },
      ] }],
    },
    {
      number: 1, response: null, receivedFromSubmitter: "2026-11-01T17:00:00Z", returnedAt: null,
      steps: [{ number: 1, status: "In progress", startedAt: "2026-11-02T17:00:00Z", completedAt: null, tasks: [
        { name: "Jane Doe", isNya: true, status: "In progress", response: null, comment: null, respondedAt: null, dueDate: "2026-11-20" },
      ] }],
    },
  ],
  files: [
    { ref: "f1", name: "mix.pdf", category: "Submission", revision: 1 },
    { ref: "f2", name: "markup.pdf", category: "Review response", revision: 1 },
    { ref: "f3", name: "old-mix.pdf", category: "Previous submission", revision: 0 },
  ],
};

function apiWith({ detail = DETAIL, blob } = {}) {
  return {
    get: vi.fn(async () => detail),
    blob: vi.fn(blob ?? (async () => new Blob(["x"]))),
  };
}

function panel(props = {}) {
  const api = props.api ?? apiWith();
  const ui = render(
    <ItemKindProvider kind="submittal">
      <SubmittalDetailPanel open itemId={ROW.id} row={ROW} list={[ROW]} api={api} onClose={() => {}}
        onNavigate={() => {}} canDownload {...props} />
    </ItemKindProvider>
  );
  return { api, ...ui };
}

describe("SubmittalDetailPanel", () => {
  it("reads the stored submittal and shows its header: number, title, state, Revision", async () => {
    const { api } = panel();
    await flush();
    expect(api.get.mock.calls[0][0]).toBe(`/submittals/${ROW.id}`);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Submittal 033100-01")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "Concrete mix design" })).toBeTruthy();
    const header = dialog.querySelector("header");
    expect(within(header).getByText("In review")).toBeTruthy();
    expect(within(header).getByText("Revision 1")).toBeTruthy();
    expect(within(dialog).getByText("Open - In Review")).toBeTruthy();
  });

  it("an unnumbered submittal says No number", async () => {
    panel({ row: { ...ROW, number: null }, api: apiWith({ detail: { ...DETAIL, submittal: { ...DETAIL.submittal, number: null } } }) });
    await flush();
    expect(screen.getByText("Submittal No number")).toBeTruthy();
  });

  it("lists review rounds newest first and marks the NYA reviewer in words", async () => {
    panel();
    await flush();
    const rounds = screen.getByRole("list", { name: "Review rounds" });
    const items = within(rounds).getAllByRole("heading", { level: 4 });
    expect(items.map((h) => h.textContent)).toEqual([expect.stringContaining("Revision 1"), expect.stringContaining("Revision 0")]);
    const nya = within(rounds).getAllByText("NYA");
    expect(nya.length).toBeGreaterThan(0);
    // words, not colour alone: the badge has a text label
    expect(nya[0].textContent).toBe("NYA");
    expect(within(rounds).getByText("See markups")).toBeTruthy();
    expect(within(rounds).getAllByText("Revise and resubmit").length).toBeGreaterThan(0);
    expect(within(rounds).getAllByText("Done").length).toBeGreaterThan(0);
  });

  it("shows the With NYA facts", async () => {
    panel();
    await flush();
    expect(screen.getByText("Received by NYA")).toBeTruthy();
    expect(screen.getByText("Responded by NYA")).toBeTruthy();
    expect(screen.getByText("Days held")).toBeTruthy();
    expect(screen.getByText("5")).toBeTruthy();
  });

  it("groups files by category and revision under headings", async () => {
    panel();
    await flush();
    const headings = screen.getAllByRole("heading").map((h) => h.textContent);
    expect(headings).toEqual(expect.arrayContaining([
      "Submission · Revision 1", "Review response · Revision 1", "Previous submission · Revision 0",
    ]));
    expect(screen.getByText("mix.pdf")).toBeTruthy();
  });

  it("a refused download (409) says why, in a status region", async () => {
    const api = apiWith({ blob: async () => { throw new ApiError(409, { error: "download_unavailable" }); } });
    panel({ api });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Download mix.pdf" }));
    await flush();
    expect(api.blob.mock.calls[0][0]).toBe(`/submittals/${ROW.id}/attachments/file`);
    const status = screen.getByRole("status");
    expect(status.textContent).toBe("ACC didn't allow the download; the file names are listed so you can open them in ACC.");
  });

  it("downloads every file as one zip named by the number", async () => {
    const api = apiWith();
    panel({ api });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: /Download all 3/ }));
    await flush();
    expect(api.blob.mock.calls[0][0]).toBe(`/submittals/${ROW.id}/attachments/zip`);
  });

  it("shows no id anywhere", async () => {
    panel();
    await flush();
    expect(UUID.test(document.body.textContent)).toBe(false);
  });

  it("Accept on a review row calls onDecide through the shell", async () => {
    const onDecide = vi.fn();
    const placement = { bucket: "review", row: { ...ROW, reason: "Tag only in the description" } };
    panel({ placement, onDecide, canDecide: true, allowDecide: true });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Accept Submittal 033100-01 into this view" }));
    expect(onDecide).toHaveBeenCalledWith(placement.row, "accepted");
  });

  it("Previous / Next move through the list", async () => {
    const onNavigate = vi.fn();
    const list = [{ id: "a", number: "1" }, ROW, { id: "c", number: "3" }];
    panel({ list, onNavigate });
    await flush();
    expect(screen.getByText("2 of 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next submittal" }));
    expect(onNavigate).toHaveBeenCalledWith(list[2]);
    fireEvent.click(screen.getByRole("button", { name: "Previous submittal" }));
    expect(onNavigate).toHaveBeenCalledWith(list[0]);
  });

  it("an NYA field edit given by the page saves from inside the panel", async () => {
    const onSave = vi.fn();
    const nyaFields = <button type="button" onClick={onSave}>Save note</button>;
    panel({ nyaFields });
    await flush();
    expect(screen.getByRole("heading", { name: "NYA fields" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(onSave).toHaveBeenCalled();
  });

  it("returns focus to what opened it on close", async () => {
    const opener = document.createElement("button");
    opener.textContent = "open";
    document.body.appendChild(opener);
    opener.focus();
    const onClose = vi.fn();
    const { rerender } = panel({ onClose });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Close submittal details" }));
    expect(onClose).toHaveBeenCalled();
    rerender(
      <ItemKindProvider kind="submittal">
        <SubmittalDetailPanel open={false} itemId={ROW.id} row={ROW} list={[ROW]} api={apiWith()} onClose={onClose} onNavigate={() => {}} />
      </ItemKindProvider>
    );
    await waitFor(() => expect(document.activeElement).toBe(opener));
    opener.remove();
  });

  it("a file not uploaded yet says so, has no download and is not counted in the zip", async () => {
    const files = [
      { ref: "f1", name: "mix.pdf", category: "Submission", revision: 1, uploaded: true },
      { ref: "f2", name: "markup.pdf", category: "Submission", revision: 1, uploaded: true },
      { ref: "f3", name: "pending.pdf", category: "Submission", revision: 1, uploaded: false },
    ];
    panel({ api: apiWith({ detail: { ...DETAIL, files } }) });
    await flush();
    expect(screen.getByText("pending.pdf")).toBeTruthy();
    expect(screen.getByText("Not uploaded yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Download pending.pdf" })).toBeNull();
    expect(screen.getByRole("button", { name: "Download mix.pdf" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Download all 2 \(\.zip\)/ })).toBeTruthy();
  });
});
