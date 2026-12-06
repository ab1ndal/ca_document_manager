// @vitest-environment jsdom
// One "Export for <layout>" item per enabled log layout; none for an empty list; today's INC 3
// item for an older server (404 -> null); a failed read is said, never an empty list.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";
import { NotFoundError } from "@/lib/api";

afterEach(cleanup);

const data = { items: [{ id: "a" }] };
function open(get) {
  const onBeforeExport = vi.fn();
  render(
    <ExportButton data={data} fields={[]} lookups={{}} meta={{ view: "INC 3", viewId: "v1" }} api={{ get, post: vi.fn() }} onBeforeExport={onBeforeExport} />
  );
  fireEvent.click(screen.getByRole("button", { name: /Export/ }));
  return onBeforeExport;
}

describe("ExportButton log layouts", () => {
  it("lists one item per enabled layout and commits an open editor first", async () => {
    const onBeforeExport = open(vi.fn(async () => ({ layouts: [{ id: "inc3-log", name: "INC 3 log" }, { id: "x", name: "Steel log" }] })));
    expect(await screen.findByText("Export for Steel log")).toBeTruthy();
    expect(screen.getByText("Export for INC 3 log")).toBeTruthy();
    expect(onBeforeExport).toHaveBeenCalled();
  });

  it("no item for an empty list", async () => {
    open(vi.fn(async () => ({ layouts: [] })));
    await screen.findByText("Export Excel");
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText(/Export for/)).toBeNull();
  });

  it("an older server (404) keeps today's INC 3 item", async () => {
    open(vi.fn(async () => {
      throw new NotFoundError({});
    }));
    expect(await screen.findByText("Export for INC 3 log")).toBeTruthy();
  });

  it("a failed read is said", async () => {
    open(vi.fn(async () => {
      throw new Error("down");
    }));
    expect(await screen.findByText(/Log exports couldn't be loaded/)).toBeTruthy();
  });

  it("a failed read is not retried in a loop; Retry or reopening reads again", async () => {
    const get = vi.fn(async () => {
      throw new Error("down");
    });
    open(get);
    await screen.findByText(/Log exports couldn't be loaded/);
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    expect(get).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    expect(get).toHaveBeenCalledTimes(2);
    const trigger = screen.getAllByRole("button", { name: /^Export/ }).find((b) => b.hasAttribute("aria-expanded"));
    fireEvent.click(trigger); // close
    fireEvent.click(trigger); // open again
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    expect(get).toHaveBeenCalledTimes(3);
  });
});
