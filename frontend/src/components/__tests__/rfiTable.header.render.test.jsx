// Smoke render of the unnamed-field column header: it once referenced <Badge> without importing
// it, so any table with an unnamed custom field crashed the whole app.
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { UnnamedHeader } from "../RFITable.jsx";
import { DEFAULT_COL_DEF } from "@/lib/gridDefaults";
import ErrorBoundary from "../ErrorBoundary.jsx";
import { NAME_MISSING } from "@/lib/fieldCatalog";

describe("UnnamedHeader", () => {
  it("renders the column name with its name-missing mark", () => {
    const html = renderToStaticMarkup(<UnnamedHeader displayName="Unnamed field 2" />);
    expect(html).toContain("Unnamed field 2");
    expect(html).toContain(NAME_MISSING);
  });
});

describe("table headers", () => {
  it("wrap when they overflow and the header row grows to fit", () => {
    expect(DEFAULT_COL_DEF.wrapHeaderText).toBe(true);
    expect(DEFAULT_COL_DEF.autoHeaderHeight).toBe(true);
    expect(DEFAULT_COL_DEF.resizable).toBe(true);
  });
});

describe("ErrorBoundary", () => {
  it("shows plain words and Reload, never the error text", () => {
    const boundary = new ErrorBoundary({ children: null });
    boundary.state = ErrorBoundary.getDerivedStateFromError(new Error("secret id 1234"));
    const html = renderToStaticMarkup(boundary.render());
    expect(html).toContain("Something went wrong");
    expect(html).toContain("Reload");
    expect(html).not.toContain("1234");
  });
});
