// Static render: the toast live region exists before the first message (screen readers only
// announce changes to a region that is already in the page).
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import Toaster from "../Toaster.jsx";

describe("Toaster", () => {
  it("keeps the live region mounted while empty", () => {
    const html = renderToStaticMarkup(<Toaster toasts={[]} onDismiss={() => {}} />);
    expect(html).toContain('aria-live="polite"');
  });

  it("renders messages inside the live region", () => {
    const html = renderToStaticMarkup(<Toaster toasts={[{ id: 1, message: "Saved.", kind: "info" }]} onDismiss={() => {}} />);
    expect(html).toMatch(/aria-live="polite".*Saved\./s);
  });

  it("shows a toast's action as a labelled button", () => {
    const toasts = [{ id: 2, message: "RFI 0123 accepted.", kind: "success", action: { label: "Undo", ariaLabel: "Undo: RFI 0123 accepted.", onClick: () => {} } }];
    const html = renderToStaticMarkup(<Toaster toasts={toasts} onDismiss={() => {}} />);
    expect(html).toMatch(/<button type="button"[^>]*aria-label="Undo: RFI 0123 accepted\."[^>]*>Undo<\/button>/);
  });
});
