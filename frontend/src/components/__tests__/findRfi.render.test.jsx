// Smoke render of the Find RFI box and its matches (static markup only — no DOM test setup):
// the box is labelled, the list shows number / title / status and never the RFI id.
// Behaviour lives in lib/findRfi.js and is tested there.
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import FindRfi, { FindRfiResults } from "../FindRfi.jsx";

const ID = "3f6c1d2e-1111-4222-8333-944455556666";
const ROWS = [
  { id: ID, number: "02027", title: "Door hardware", status: "Closed", match: "exact" },
  { id: "b", number: "02027.1", title: "", status: "Open (Rev. 1)", match: "suffix" },
];
const idFor = (i) => `opt-${i}`;

describe("FindRfi", () => {
  it("renders a labelled search box", () => {
    const html = renderToStaticMarkup(<FindRfi api={{ get: () => new Promise(() => {}) }} />);
    expect(html).toContain('role="search"');
    expect(html).toContain('role="combobox"');
    expect(html).toContain("Find an RFI by number");
    expect(html).toContain('placeholder="Find RFI #"');
  });

  it("lists matches without ids", () => {
    const html = renderToStaticMarkup(
      <FindRfiResults listId="l" query="2027" results={ROWS} active={0} message="" idFor={idFor} onPick={() => {}} />
    );
    expect(html).toContain("RFIs numbered “2027”");
    expect(html).toContain("02027.1");
    expect(html).toContain("Untitled RFI");
    expect(html).toContain("Open (Rev. 1)");
    expect(html).toContain('aria-selected="true"');
    expect(html).not.toContain(ID);
  });

  it("names prefix matches and shows a message instead of a list", () => {
    const prefix = ROWS.map((r) => ({ ...r, match: "prefix" }));
    expect(
      renderToStaticMarkup(<FindRfiResults listId="l" query="0202" results={prefix} active={-1} idFor={idFor} onPick={() => {}} />)
    ).toContain("Numbers starting with “0202”");
    const none = renderToStaticMarkup(
      <FindRfiResults listId="l" query="9" results={[]} message="No RFI numbered “9”." idFor={idFor} onPick={() => {}} />
    );
    expect(none).toContain("No RFI numbered “9”.");
    expect(none).not.toContain("listbox");
  });
});
