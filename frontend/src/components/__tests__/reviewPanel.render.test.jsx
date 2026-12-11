// Static render (no DOM setup): Needs review is collapsed to one line by default, opens on request,
// and the notice line shows one notice with the rest behind "Details".
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import ReviewPanel from "../ReviewPanel.jsx";
import NoticeLine from "../NoticeLine.jsx";
import { buildNotices } from "@/lib/notices";
import { readUiFlag, uiPrefKey } from "@/lib/uiPrefs";

const REVIEW = Array.from({ length: 28 }, (_, i) => ({ id: `r${i}`, customIdentifier: String(100 + i), title: `Question ${i}` }));
const ACCEPTED = [{ id: "a1", customIdentifier: "7", title: "Taken" }];

describe("ReviewPanel", () => {
  it("is collapsed by default: one line with the count and Show, no Accept/Reject", () => {
    const html = renderToStaticMarkup(<ReviewPanel review={REVIEW} accepted={ACCEPTED} onDecide={() => {}} />);
    expect(html).toContain("Needs review");
    expect(html).toContain(">28<");
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("Show");
    expect(html).toContain("1 accepted");
    expect(html).not.toContain("Accept RFI");
    expect(html).not.toContain("Question 0");
    // the heading stays, so focus can return to it after a decision
    expect(html).toContain('id="review-panel-heading"');
  });

  it("open: lists the RFIs with Accept/Reject in a height-capped scroll area", () => {
    const html = renderToStaticMarkup(<ReviewPanel review={REVIEW} open onOpenChange={() => {}} onDecide={() => {}} />);
    expect(html).toContain('aria-expanded="true"');
    expect(html).toContain("Hide");
    expect(html).toContain("Accept RFI 100 into this view");
    expect(html).toContain("Reject RFI 127 from this view");
    expect(html).toMatch(/max-h-64[^"]*overflow-y-auto/);
  });

  it("view-only people see no buttons when open", () => {
    const html = renderToStaticMarkup(<ReviewPanel review={REVIEW} open allowDecide={false} onDecide={() => {}} />);
    expect(html).toContain("view only");
    expect(html).not.toContain("Accept RFI");
  });
});

describe("ReviewPanel days late tag", () => {
  it("shows a row's own days late (overdue filter) and nothing otherwise", () => {
    const rows = [{ id: "a", number: "100", title: "t", _daysLate: 36 }, { id: "b", number: "127", title: "u" }];
    const html = renderToStaticMarkup(<ReviewPanel review={rows} open onOpenChange={() => {}} onDecide={() => {}} />);
    expect(html).toContain("36 days late");
    expect(html.match(/ late/g)).toHaveLength(1);
  });
});

describe("remembered open/closed", () => {
  it("is per user and defaults to closed when nothing (or no storage) is there", () => {
    expect(uiPrefKey("user-a", "reviewOpen")).not.toBe(uiPrefKey("user-b", "reviewOpen"));
    expect(uiPrefKey("user-a", "reviewOpen").startsWith("cadm:")).toBe(false); // survives sign-out cache clear
    expect(readUiFlag("user-a", "reviewOpen", false)).toBe(false);
  });
});

describe("NoticeLine", () => {
  it("renders nothing without notices", () => {
    expect(renderToStaticMarkup(<NoticeLine notices={[]} />)).toBe("");
  });

  it("one neutral line: first notice, how many more, Details closed", () => {
    const notices = buildNotices({ warnings: ["details pending for 3993 RFIs"], historyUnread: 4, detailWaiting: 3993 });
    const html = renderToStaticMarkup(<NoticeLine notices={notices} />);
    expect(html).toContain("4 RFIs not checked yet");
    expect(html).toContain("1 more");
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("details pending");
    expect(html).not.toContain("<li");
    expect(html).not.toMatch(/bg-amber|bg-rose/);
  });

  it("Details lists every notice once", () => {
    const notices = buildNotices({ historyUnread: 4, detailWaiting: 3993 });
    const html = renderToStaticMarkup(<NoticeLine notices={notices} defaultOpen />);
    expect(html.match(/<li/g)).toHaveLength(2);
    expect(html).toContain("3,993 closed RFIs waiting for a refresh");
  });
});

describe("ReviewPanel icons", () => {
  it("hides every decorative icon from screen readers", () => {
    const html = renderToStaticMarkup(<ReviewPanel review={REVIEW.slice(0, 2)} accepted={ACCEPTED} onDecide={() => {}} open />);
    const svgs = html.match(/<svg[^>]*>/g) || [];
    expect(svgs.length).toBeGreaterThan(2);
    for (const svg of svgs) expect(svg).toContain('aria-hidden="true"');
  });
});

describe("ReviewPanel with submittal revision rows", () => {
  it("lists two revision rows of one submittal as rev 0 and rev 1, never by id", async () => {
    const { ItemKindProvider } = await import("@/hooks/useItemKind");
    const rows = [
      { id: "s1~1", number: "03 30 00-12", revision: 1, title: "Rebar" },
      { id: "s1~0", number: "03 30 00-12", revision: 0, title: "Rebar", state: "Superseded" },
    ];
    const html = renderToStaticMarkup(
      <ItemKindProvider kind="submittal">
        <ReviewPanel review={rows} open onOpenChange={() => {}} onDecide={() => {}} />
      </ItemKindProvider>
    );
    expect(html).toContain(">03 30 00-12 rev 1<");
    expect(html).toContain(">03 30 00-12 rev 0<");
    expect(html).toContain("Accept Submittal 03 30 00-12 rev 0 into this view");
    expect(html).not.toContain("s1~");
  });
});
