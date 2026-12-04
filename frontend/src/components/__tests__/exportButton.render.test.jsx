// Static render: the Export button is a plain disclosure (no ARIA menu roles it could not honour).
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import ExportButton from "../ExportButton.jsx";

describe("ExportButton", () => {
  it("is a disclosure button, not an ARIA menu", () => {
    const html = renderToStaticMarkup(<ExportButton data={{ items: [{ id: "a" }] }} fields={[]} lookups={{}} meta={{ view: "INC 3" }} />);
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("aria-haspopup");
    expect(html).not.toContain('role="menu');
  });
});
