// @vitest-environment jsdom
// A finished Excel export is reported for the audit log (fire and forget); a failed one is not.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";

beforeEach(() => {
  window.URL.createObjectURL = vi.fn(() => "blob:x");
  window.URL.revokeObjectURL = vi.fn();
});
afterEach(cleanup);

describe("ExportButton audit", () => {
  it("posts kind, view, group and row count after the Excel file is saved", async () => {
    const api = { post: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn() };
    const data = { items: [{ id: "a" }, { id: "b" }], review: [{ id: "c" }] };
    render(<ExportButton data={data} fields={[]} lookups={{}} meta={{ view: "INC 3" }} group="closed" api={api} />);
    fireEvent.click(screen.getByRole("button", { name: /export/i }));
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(api.post.mock.calls[0][0]).toBe("/audit/export");
    expect(api.post.mock.calls[0][1]).toEqual({ kind: "excel", view: "INC 3", group: "closed", rows: 3 });
  }, 20000);

  it("a failing audit call never surfaces to the user", async () => {
    const api = { post: vi.fn(() => Promise.reject(new Error("down"))), get: vi.fn() };
    const onToast = vi.fn();
    render(<ExportButton data={{ items: [{ id: "a" }] }} fields={[]} lookups={{}} meta={{ view: "INC 3" }} api={api} onToast={onToast} />);
    fireEvent.click(screen.getByRole("button", { name: /export/i }));
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    await new Promise((r) => setTimeout(r, 0));
    expect(onToast).not.toHaveBeenCalled();
  }, 20000);

  it("warns after the file is saved when columns had to be left out", async () => {
    const api = { post: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn() };
    const onToast = vi.fn();
    render(<ExportButton data={{ items: [{ id: "a" }] }} fields={[]} lookups={{}} meta={{ view: "INC 3" }} api={api}
      onToast={onToast} fieldsWarning="This export leaves out 1 custom column." />);
    fireEvent.click(screen.getByRole("button", { name: /export/i }));
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("This export leaves out 1 custom column.", "warning"),
      { timeout: 10000 });
  }, 20000);
});
