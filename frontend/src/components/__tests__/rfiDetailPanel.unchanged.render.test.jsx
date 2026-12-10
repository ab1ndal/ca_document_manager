// @vitest-environment jsdom
// The RFI panel after the shell split (submittals plan Task 12) renders exactly what it rendered
// before: the snapshot was written by the panel as it was before the split.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import RFIDetailPanel from "../RFIDetailPanel.jsx";

afterEach(cleanup);

const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

const RFI = {
  id: "r2",
  customIdentifier: "05221",
  title: "Slab edge at grid C",
  status: "open",
  question: "Confirm the slab edge.",
  dueDate: "2026-12-20",
  createdAt: "2026-11-01T17:00:00Z",
  responses: [{ id: "x1", createdBy: "U1", text: "See SK-1", status: "answered", createdAt: "2026-11-03T17:00:00Z" }],
  virtualFolderUrn: "urn:f",
};
const DETAIL = {
  rfi: RFI,
  receivedByNyaAt: "2026-11-02T17:00:00Z",
  nyaAwaiting: true,
  attachments: [{ name: "SK-1.pdf", ref: "a1", kind: "response", responseId: "x1" }, { name: "plan.pdf", ref: "a2" }],
  comments: [{ at: "2026-11-04T17:00:00Z", who: "Ann Lee", text: "Thanks" }],
  activity: [{ at: "2026-11-03T17:00:00Z", who: "Ann Lee", action: "answered", changes: [] }],
  involvement: null,
};
const LIST = [{ id: "r1", customIdentifier: "05220" }, { id: "r2", customIdentifier: "05221" }, { id: "r3", customIdentifier: "05222" }];

describe("RFIDetailPanel after the shell split", () => {
  it("renders today's RFI panel (header, sections, review bar)", async () => {
    vi.setSystemTime(new Date("2026-12-06T18:00:00Z"));
    const api = { get: vi.fn(async () => DETAIL) };
    const placement = { bucket: "review", row: { ...RFI, reason: "Title says INC 3" } };
    render(
      <RFIDetailPanel open rfiId="r2" row={LIST[1]} list={LIST} api={api} onClose={() => {}} onNavigate={() => {}}
        lookups={{ people: { U1: "Ann Lee" } }} canDownload placement={placement} onDecide={() => {}} canDecide allowDecide
        nyaFields={<p>NYA field editor</p>} />
    );
    await flush();
    expect(document.body.innerHTML).toMatchSnapshot();
    vi.useRealTimers();
  });
});
