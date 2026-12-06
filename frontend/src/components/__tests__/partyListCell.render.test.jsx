// @vitest-environment jsdom
// Submittal table cells: party lists (names, NYA badge in words, the reviewer's response), the
// number cell ("No number" for unnumbered items), the files download keyed by the kind, and no
// "Unknown user" (submittal names arrive as text / partylist, never as user ids).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ApiError } from "@/lib/api";
import { DownloadCell, PartyListCell, RfiNumberCell } from "../RFITable.jsx";
import { ItemKindProvider } from "@/hooks/useItemKind";
import { formatCell } from "@/lib/cellFormat";

afterEach(cleanup);

// the party fields of backend submittal_fields.BUILTIN_FIELDS with their types
const BUILTIN_TYPES_FOR_TEST = { manager: "string", subcontractor: "string", ballInCourt: "partylist", reviewers: "partylist", watchers: "partylist" };

const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

const sub = (node) => render(<ItemKindProvider kind="submittal">{node}</ItemKindProvider>);

describe("PartyListCell", () => {
  it("renders every reviewer, an NYA badge on NYA's, and the response word", () => {
    const value = [
      { name: "Jane Doe", isNya: true, response: "Approved", open: false },
      { name: "Unnamed company 1", isNya: false },
    ];
    sub(<PartyListCell value={value} />);
    expect(screen.getByText("Jane Doe")).toBeTruthy();
    expect(screen.getByText("Unnamed company 1")).toBeTruthy();
    const badges = screen.getAllByText("NYA");
    expect(badges).toHaveLength(1);
    expect(screen.getByText("Approved")).toBeTruthy();
  });

  it("a Ball in court cell renders its names; an empty one shows a dash", () => {
    sub(<PartyListCell value={[{ name: "Raj Patel", isNya: false }, { name: "NYA Engineers", isNya: true }]} />);
    expect(screen.getByText("Raj Patel")).toBeTruthy();
    expect(screen.getByText("NYA Engineers")).toBeTruthy();
    cleanup();
    sub(<PartyListCell value={[]} />);
    expect(screen.getByText("-")).toBeTruthy();
  });
});

describe("submittal number cell", () => {
  it("shows the number, or No number (muted) when it has none", () => {
    sub(<RfiNumberCell value="033100-01" data={{ id: "s1", number: "033100-01" }} />);
    expect(screen.getByText("033100-01")).toBeTruthy();
    cleanup();
    sub(<RfiNumberCell value={null} data={{ id: "s1", number: null }} />);
    expect(screen.getByText("No number")).toBeTruthy();
  });
});

describe("submittal files download cell", () => {
  it("downloads the zip from the submittal route, labelled with the noun and number", async () => {
    const api = { blob: vi.fn(async () => new Blob(["x"])) };
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x");
    globalThis.URL.revokeObjectURL = vi.fn();
    sub(<DownloadCell value={3} data={{ id: "s1", number: "033100-01" }} context={{ api, canDownload: true }} />);
    const button = screen.getByRole("button", { name: "Download all attachments of Submittal 033100-01 as a zip" });
    fireEvent.click(button);
    await flush();
    expect(api.blob.mock.calls[0][0]).toBe("/submittals/s1/attachments/zip");
  });

  it("no files -> a dash", () => {
    sub(<DownloadCell value={0} data={{ id: "s1", number: "1" }} context={{ api: {}, canDownload: true }} />);
    expect(screen.getByText("-")).toBeTruthy();
  });

  it("a refused download (409) shows the words in the cell too", async () => {
    const onToast = vi.fn();
    const api = { blob: vi.fn(async () => { throw new ApiError(409, { error: "download_unavailable" }); }) };
    sub(<DownloadCell value={2} data={{ id: "s1", number: "1" }} context={{ api, onToast, canDownload: true }} />);
    fireEvent.click(screen.getByRole("button"));
    await flush();
    const words = "ACC didn't allow the download; the file names are listed so you can open them in ACC.";
    expect(screen.getByRole("status").textContent).toBe(words);
    expect(onToast).toHaveBeenCalledWith(words, "error");
  });
});

describe("no Unknown user in submittal cells", () => {
  it("every submittal field type formats names as given", () => {
    const row = {
      manager: "Raj Patel", subcontractor: "Acme Concrete",
      ballInCourt: [{ name: "Jane Doe", isNya: true }], reviewers: [{ name: "Unnamed role 2", isNya: false }],
      watchers: [{ name: "Bo Chu", isNya: false }],
    };
    for (const [key, type] of Object.entries(BUILTIN_TYPES_FOR_TEST)) {
      if (!(key in row)) continue;
      expect(formatCell(row[key], { key, type }, { people: {} })).not.toMatch(/Unknown user/);
    }
  });
});
