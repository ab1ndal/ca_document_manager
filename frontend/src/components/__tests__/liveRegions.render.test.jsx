// Static render: live regions wrap only the status text, never the buttons next to it (a screen
// reader would otherwise re-read "Sync now" / "Details" on every status change).
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import SyncStatus from "../SyncStatus.jsx";
import NoticeLine from "../NoticeLine.jsx";

const statusRegion = (html) => {
  const start = html.indexOf('role="status"');
  expect(start).toBeGreaterThan(-1);
  // The region ends at the first button after it (both components put buttons after the text).
  return html.slice(start, html.indexOf("<button", start));
};

describe("live regions", () => {
  it("SyncStatus announces the status text only", () => {
    const html = renderToStaticMarkup(
      <SyncStatus sync={{ running: true }} refreshInfo={{ checking: false, result: null }} onSyncNow={() => {}} canFullSync />
    );
    expect(html).not.toContain("aria-live");
    expect(html.match(/role="status"/g)).toHaveLength(1);
    const region = statusRegion(html);
    expect(region).toContain("Sync running");
    expect(region).not.toContain("Sync now");
    expect(html).toContain("Sync now");
  });

  it("NoticeLine announces the notice text only", () => {
    const html = renderToStaticMarkup(<NoticeLine notices={[{ key: "a", text: "Two RFIs are gone from ACC." }]} />);
    const region = statusRegion(html);
    expect(region).toContain("Two RFIs are gone from ACC.");
    expect(region).not.toContain("Details");
  });
});
