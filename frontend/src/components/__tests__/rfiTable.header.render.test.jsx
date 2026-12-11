// Smoke render of the unnamed-field column header: it once referenced <Badge> without importing
// it, so any table with an unnamed custom field crashed the whole app.
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { UnnamedHeader, fieldColumn } from "../RFITable.jsx";
import { NyaHeader, NyaEditableHeader } from "../internal/InternalCell.jsx";
import { DEFAULT_COL_DEF, HEADER_CHROME_PX, HEADER_MARK_PX, MIN_COL_WIDTH, headerMinWidth } from "@/lib/gridDefaults";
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

// Every header wraps (custom header components too: no `truncate`), and the stretching columns
// keep a readable minimum so a wide view scrolls sideways instead of squeezing them.
describe("header wrap and horizontal scroll", () => {
  it("custom headers (NYA, unnamed) wrap their text instead of truncating it", () => {
    for (const html of [
      renderToStaticMarkup(<UnnamedHeader displayName="Unnamed field 2" />),
      renderToStaticMarkup(<NyaHeader displayName="Engineer assigned to the RFI" />),
      renderToStaticMarkup(<NyaEditableHeader displayName="Engineer assigned to the RFI" />),
    ]) {
      // the name wraps (the small badge beside it may stay on one line)
      expect(html).toMatch(/<span class="grid-header-text min-w-0">/);
      expect(html).not.toMatch(/\btruncate\b/);
    }
  });

  it("every column has a readable minimum width; the number column stays pinned", () => {
    expect(DEFAULT_COL_DEF.minWidth).toBeGreaterThanOrEqual(100);
    const fields = [
      { key: "title", type: "string", label: "Title" },
      { key: "question", type: "string", label: "Question" },
      { key: "location", type: "string", label: "Location details" },
      { key: "assignedTo", type: "userId", label: "Assigned to" },
      { key: "customIdentifier", type: "string", label: "RFI #" },
      { key: "nya:1", label: "Engr", internal: { id: 1, type: "text", name: "Engr" } },
      { key: "nya:2", label: "Notes", internal: { id: 2, type: "notes", name: "Notes" } },
      { key: "nya:3", label: "Team", internal: { id: 3, type: "person", name: "Team" } },
    ];
    for (const f of fields) {
      const col = fieldColumn(f, {}, true);
      if (col.flex) expect(col.minWidth, f.key).toBeGreaterThanOrEqual(MIN_COL_WIDTH.text);
      else expect(col.width ?? col.minWidth, f.key).toBeGreaterThanOrEqual(100);
      // nothing per column turns header wrapping off
      expect(col.wrapHeaderText, f.key).not.toBe(false);
      expect(col.autoHeaderHeight, f.key).not.toBe(false);
    }
    expect(fieldColumn(fields[4], {}, true).pinned).toBe("left");
  });

  it("fixed-width columns keep their width: their minimum never exceeds it", () => {
    const fixed = [
      { key: "customIdentifier", type: "string", label: "RFI #" },
      { key: "dueDate", type: "date", label: "Due (ACC)" },
      { key: "createdAt", type: "datetime", label: "Created" },
      { key: "status", type: "string", label: "Status" },
      { key: "count", type: "int", label: "Count" },
      { key: "flag", type: "boolean", label: "Flag" },
      { key: "nya:4", label: "Date", internal: { id: 4, type: "date", name: "Date" } },
      { key: "nya:5", label: "Hours", internal: { id: 5, type: "number", name: "Hours" } },
      { key: "nya:6", label: "Done", internal: { id: 6, type: "yesno", name: "Done" } },
    ];
    for (const f of fixed) {
      const col = fieldColumn(f, {}, true);
      expect(col.flex, f.key).toBe(0);
      expect(col.width, f.key).toBeGreaterThan(0);
      expect(col.minWidth ?? DEFAULT_COL_DEF.minWidth, f.key).toBeLessThanOrEqual(col.width);
    }
  });

  it("a header word never splits: each column is at least its longest word wide", () => {
    const measure = (text) => text.length * 10; // a stand-in for the header font
    const long = { key: "x1", type: "string", label: "Responsibility" }; // 14 letters
    const col = fieldColumn(long, {}, true, undefined, undefined, measure);
    expect(col.minWidth).toBeGreaterThanOrEqual(140 + HEADER_CHROME_PX);
    expect(col.minWidth).toBe(Math.max(MIN_COL_WIDTH.text, headerMinWidth("Responsibility", measure)));
    // a fixed-width column grows to fit (its width never falls under its minimum)
    const date = fieldColumn({ key: "d1", type: "date", label: "Superintendent reviewed" }, {}, true, undefined, undefined, measure);
    expect(date.minWidth).toBe(140 + HEADER_CHROME_PX);
    expect(date.width).toBe(date.minWidth);
    // NYA and unnamed headers keep room for their marks
    const nya = fieldColumn({ key: "nya:9", label: "Responsibility", internal: { id: 9, type: "text", name: "Responsibility" } }, {}, true, undefined, undefined, measure);
    expect(nya.minWidth).toBe(140 + HEADER_CHROME_PX + HEADER_MARK_PX.nya);
    // short headers keep the usual minimum
    expect(fieldColumn({ key: "x2", type: "string", label: "Title words" }, {}, true, undefined, undefined, measure).minWidth).toBe(MIN_COL_WIDTH.text);
  });

  it("header CSS wraps between words only (no overflow-wrap: anywhere)", () => {
    const css = fs.readFileSync(fileURLToPath(new URL("../../index.css", import.meta.url)), "utf8");
    expect(css).not.toMatch(/overflow-wrap:\s*anywhere/);
    expect(css).toMatch(/\.ag-header-cell-wrap-text \.grid-header-text\s*\{[^}]*word-break:\s*normal/);
  });

  it("the grid never fits columns into the viewport (that hides the horizontal scrollbar)", () => {
    const src = fs.readFileSync(fileURLToPath(new URL("../RFITable.jsx", import.meta.url)), "utf8");
    expect(src).not.toMatch(/sizeColumnsToFit|suppressHorizontalScroll|autoSizeStrategy|fitGridWidth/);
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
