// @vitest-environment jsdom
// The export waits for outstanding NYA saves (onBeforeExport) and stops loudly on unresolved ones.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";

afterEach(cleanup);

const data = { items: [{ id: "a" }] };
const flush = async () => {
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
};

describe("ExportButton before export", () => {
  it("stops the export with a loud message when saves are unresolved", async () => {
    const onToast = vi.fn();
    const post = vi.fn();
    const onBeforeExport = vi.fn(async () => "2 NYA changes aren't saved.");
    render(
      <ExportButton data={data} fields={[]} lookups={{}} meta={{ view: "INC 3", viewId: "v1" }}
        api={{ get: vi.fn(async () => ({ layouts: [] })), post }} onToast={onToast} onBeforeExport={onBeforeExport} />
    );
    fireEvent.click(screen.getByRole("button", { name: /Export/ }));
    fireEvent.click(await screen.findByText("Export Excel"));
    await flush();
    expect(onToast).toHaveBeenCalledWith("2 NYA changes aren't saved.", "error");
    expect(post).not.toHaveBeenCalled();
  });
});
