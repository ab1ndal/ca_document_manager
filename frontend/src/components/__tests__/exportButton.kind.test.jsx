// @vitest-environment jsdom
// The export by document kind: the Excel file is named by the kind (RFI_Export unchanged,
// Submittal_Export for submittals), the audit says the kind, the older-server INC 3 fallback is
// RFI-only, and a submittal view's Submittals log export runs and is audited as submittal_log.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";
import { ItemKindProvider } from "@/hooks/useItemKind";
import { NotFoundError } from "@/lib/api";

let saved;
vi.mock("@/lib/download", () => ({ downloadXlsx: (buf, name) => saved.push(name) }));

beforeEach(() => {
  saved = [];
});
afterEach(cleanup);

const data = { items: [{ id: "a", number: "033100-01" }], review: [] };

function renderKind(kind, api, meta = { view: "INC 3" }) {
  render(
    <ItemKindProvider kind={kind}>
      <ExportButton data={data} fields={[]} lookups={{}} meta={meta} group="all" api={api} />
    </ItemKindProvider>
  );
  fireEvent.click(screen.getByRole("button", { name: /export/i }));
}

describe("ExportButton by kind", () => {
  it("a submittal view's Excel file starts with Submittal_Export and the audit names the kind", async () => {
    const api = { post: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn() };
    renderKind("submittal", api);
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(saved[0]).toMatch(/^Submittal_Export_INC_3_/);
    expect(api.post.mock.calls[0][1]).toEqual({ kind: "excel", view: "INC 3", group: "all", rows: 1, itemKind: "submittal" });
  }, 20000);

  it("the RFI Excel file is still RFI_Export and its audit body is unchanged", async () => {
    const api = { post: vi.fn(() => Promise.resolve({ ok: true })), get: vi.fn() };
    renderKind("rfi", api);
    fireEvent.click(screen.getByRole("button", { name: /export excel/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(saved[0]).toMatch(/^RFI_Export_INC_3_/);
    expect(api.post.mock.calls[0][1]).toEqual({ kind: "excel", view: "INC 3", group: "all", rows: 1 });
  }, 20000);

  it("an older server (404) offers the INC 3 log only on RFI views", async () => {
    const get = vi.fn(async () => {
      throw new NotFoundError({});
    });
    renderKind("submittal", { get, post: vi.fn() }, { view: "INC 3", viewId: "sub-inc-3" });
    await screen.findByText("Export Excel");
    for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText(/Export for INC 3 log/)).toBeNull();
  });

  it("a submittal view exports its Submittals log, audited as submittal_log", async () => {
    const layout = {
      id: "inc3-submittals", name: "Submittals log", headers: ["Submittal No.", "Rec'd", "Due (+21 days)", "Due (ACC)"],
      team: [], overridable: [], mapping: {}, notInLayout: [], reviewDays: 21,
    };
    const get = vi.fn(async (url) => {
      if (url.includes("/log-layouts")) return { layouts: [layout] };
      return { items: [{ id: "s1", number: "033100-01", receivedByNyaAt: "2026-11-02T17:00:00Z", nyaDueDate: "2026-11-20" }] };
    });
    const api = { get, post: vi.fn(() => Promise.resolve({ ok: true })) };
    renderKind("submittal", api, { view: "INC 3", viewId: "sub-inc-3" });
    fireEvent.click(await screen.findByText("Export for Submittals log"));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1), { timeout: 10000 });
    expect(saved[0]).toMatch(/^Submittals_Log_INC_3_/);
    expect(api.post.mock.calls[0][1]).toEqual({ kind: "submittal_log", view: "INC 3", group: "all", rows: 1, itemKind: "submittal" });
  }, 20000);
});
