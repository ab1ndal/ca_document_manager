// @vitest-environment jsdom
// The setup page's list of shared views: a view with a review pile says so in plain words. It is
// a fact about the view, not an action, so it never looks like a button (a bordered pill read as
// one and did nothing when pressed).
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import ViewsSection from "../ViewsSection.jsx";

afterEach(cleanup);

const listing = {
  mode: "conditions",
  views: [
    { id: "inc-1", name: "INC 1", visibility: "shared", position: 0, hasReview: true },
    { id: "all-1", name: "All RFIs", visibility: "shared", position: 1, hasReview: false },
  ],
};

function show() {
  const api = { get: vi.fn().mockResolvedValue({ value: [] }), post: vi.fn() };
  render(
    <ViewsSection api={api} project={{ sync: {} }} listingState={{ state: "ready", listing }} canEditSettings canEditRules
      onChanged={vi.fn()} onEditViews={() => {}} onToast={vi.fn()} />
  );
}

describe("ViewsSection: the views list", () => {
  it("says what a review pile does, as plain text, not a button-like pill", () => {
    show();
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    const note = screen.getByText("Doubts go to Needs review");
    expect(rows[0].contains(note)).toBe(true);
    expect(rows[1].textContent).not.toMatch(/Needs review/);
    // no pill: no border, fill or rounded chip on the words
    expect(note.className).not.toMatch(/\b(border|rounded-full|bg-)/);
    expect(screen.queryByText("Review rules")).toBeNull();
    // the only buttons in the list rows: none (the label is not pressable)
    for (const row of rows) expect(row.querySelector("button")).toBeNull();
  });
});
