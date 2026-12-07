// Smoke render of the view-group switch (static markup only — no DOM test setup): four
// choices with their counts, the chosen one checked, and the arrow-key order.
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import GroupSwitch from "../GroupSwitch.jsx";
import { nextGroupKey } from "@/lib/viewGroups";

const COUNTS = { with_nya: 42, open_other: 118, closed: 1204, all: 1364 };
const checkedChoice = (html) => html.split("<button").find((b) => b.includes('aria-checked="true"')) || "";

describe("GroupSwitch", () => {
  it("renders four labelled choices with counts, the default checked", () => {
    const html = renderToStaticMarkup(<GroupSwitch value="with_nya" counts={COUNTS} onChange={() => {}} />);
    expect(html).toContain('role="radiogroup"');
    expect(html.match(/role="radio"/g)).toHaveLength(4);
    for (const label of ["With NYA now", "Open, with others", "Closed", "All"]) expect(html).toContain(label);
    expect(html).toContain("42 RFIs NYA took part in");
    expect(html).toContain("1,204 RFIs NYA took part in");
    expect(html).toContain("1,364 RFIs NYA took part in");
    expect(html.match(/aria-checked="true"/g)).toHaveLength(1);
    // only the checked choice is in the tab order (roving tabindex)
    expect(html.match(/tabindex="0"/g)).toHaveLength(1);
    expect(checkedChoice(html)).toContain("With NYA now");
  });

  it("checks the chosen group; unknown value falls back to the default", () => {
    const html = renderToStaticMarkup(<GroupSwitch value="closed" counts={COUNTS} onChange={() => {}} />);
    expect(checkedChoice(html)).toContain("Closed");
    const bogus = renderToStaticMarkup(<GroupSwitch value="nope" counts={COUNTS} onChange={() => {}} />);
    expect(checkedChoice(bogus)).toContain("With NYA now");
  });

  it("missing counts read as zero", () => {
    const html = renderToStaticMarkup(<GroupSwitch value="with_nya" counts={{}} onChange={() => {}} />);
    expect(html.match(/0 RFIs NYA took part in/g)).toHaveLength(4);
  });

  it("arrow keys move through the groups and wrap; Home/End jump; other keys do nothing", () => {
    expect(nextGroupKey("with_nya", "ArrowRight")).toBe("open_other");
    expect(nextGroupKey("with_nya", "ArrowDown")).toBe("open_other");
    expect(nextGroupKey("with_nya", "ArrowLeft")).toBe("all");
    expect(nextGroupKey("all", "ArrowRight")).toBe("with_nya");
    expect(nextGroupKey("closed", "ArrowUp")).toBe("open_other");
    expect(nextGroupKey("closed", "Home")).toBe("with_nya");
    expect(nextGroupKey("open_other", "End")).toBe("all");
    expect(nextGroupKey("closed", "Enter")).toBeNull();
  });
});

describe("GroupSwitch counts title by kind", () => {
  it("submittals count revision rows; RFIs unchanged", async () => {
    const { ItemKindProvider } = await import("@/hooks/useItemKind");
    const sub = renderToStaticMarkup(
      <ItemKindProvider kind="submittal">
        <GroupSwitch value="with_nya" counts={COUNTS} onChange={() => {}} />
      </ItemKindProvider>
    );
    expect(sub).toContain('title="Counts are submittal revisions NYA took part in; each revision is its own row"');
    const rfi = renderToStaticMarkup(<GroupSwitch value="with_nya" counts={COUNTS} onChange={() => {}} />);
    expect(rfi).toContain('title="Counts are RFIs NYA took part in"');
  });
});
