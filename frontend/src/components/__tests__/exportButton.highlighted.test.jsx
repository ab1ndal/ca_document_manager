// @vitest-environment jsdom
// With a highlight filter on, the Excel export writes only the highlighted Included rows (Needs
// review stays whole), says so in the
// menu and the file name; without one it writes the whole group (as before).
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";
import { HIGHLIGHTED_EXPORT_LINE } from "@/lib/exportSheets";

let saved;
vi.mock("@/lib/download", () => ({ downloadXlsx: (buf, name) => saved.push(name) }));

beforeEach(() => {
  saved = [];
});
afterEach(cleanup);

const data = {
  items: [{ id: "a", flags: ["late"] }, { id: "b", flags: [] }],
  review: [{ id: "c", flags: ["late"] }, { id: "d" }],
  flagDefs: [{ key: "late", label: "Late", color: "orange", active: true }],
};

function run(highlightFilter) {
  const api = { post: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn() };
  render(<ExportButton data={data} fields={[]} lookups={{}} meta={{ view: "INC 3" }} group="all" api={api} highlightFilter={highlightFilter} />);
  fireEvent.click(screen.getByRole("button", { name: /export/i }));
  return api;
}

describe("ExportButton highlight filter", () => {
  it("exports only the highlighted included rows (Needs review whole) and names the file", async () => {
    const api = run({ keys: ["late"], names: ["Late"] });
    expect(screen.getByText(HIGHLIGHTED_EXPORT_LINE)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(api.post.mock.calls[0][1].rows).toBe(3); // a + both review rows
    expect(saved[0]).toMatch(/^RFI_Export_INC_3_All_Highlighted_.+\.xlsx$/);
  }, 20000);

  it("exports the whole group without a filter", async () => {
    const api = run(null);
    expect(screen.getByText("This view, with Needs review and About")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(api.post.mock.calls[0][1].rows).toBe(4);
    expect(saved[0]).not.toMatch(/Highlighted/);
  }, 20000);
});
