// @vitest-environment jsdom
// The table's ⓘ (compact layout): how the table works (the click model) and the row colours,
// behind one button instead of two lines above the table.
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import TableInfo from "../TableInfo.jsx";
import { editHelp, readHelp } from "@/lib/internalEditing";
import { kindUi, legendFor } from "@/lib/itemKinds";

afterEach(cleanup);

const openInfo = async () => {
  fireEvent.click(screen.getByRole("button", { name: "How this table works" }));
  return screen.findByRole("dialog");
};

describe("TableInfo", () => {
  it("holds the help text and every row colour", async () => {
    const legend = legendFor(kindUi("rfi"), []);
    render(<TableInfo help={editHelp("rfi")} legend={legend} />);
    expect(screen.queryByText(/Double-click/)).toBeNull(); // closed: nothing above the table
    const pop = await openInfo();
    expect(within(pop).getByText(editHelp("rfi"))).toBeTruthy();
    expect(within(pop).getByText("Row colour")).toBeTruthy();
    for (const l of legend) expect(within(pop).getByText(l.label)).toBeTruthy();
  });

  it("submittal words and colours", async () => {
    const legend = legendFor(kindUi("submittal"), []);
    render(<TableInfo help={readHelp("submittal")} legend={legend} />);
    const pop = await openInfo();
    expect(within(pop).getByText(/open the full submittal/)).toBeTruthy();
    for (const l of legend) expect(within(pop).getByText(l.label)).toBeTruthy();
  });
});

describe("help words (the click model)", () => {
  it("edit: one click edits an NYA cell, double-click opens, Tab moves", () => {
    const h = editHelp("rfi");
    expect(h).toMatch(/One click on an NYA cell .* edits it/);
    expect(h).toContain("Double-click a row");
    expect(h).toContain("Tab saves and moves on");
  });
  it("read only: double-click opens, Tab moves", () => {
    expect(readHelp("rfi")).toBe("Double-click a row (or press Enter) to open the full RFI. Tab moves to the next cell.");
  });
});
