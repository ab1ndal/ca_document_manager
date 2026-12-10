// @vitest-environment jsdom
// The due chips under "NYA due (calculated)" and "Due (ACC)" show overdue / due today / due in
// only while the RFI is awaiting NYA (the server's `nyaAwaiting`); an open RFI NYA already
// answered shows "Answered <date>" under ours and no chip under ACC's (2.7.3).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import RFIDetailPanel from "../RFIDetailPanel.jsx";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

const RFI = {
  id: "r1",
  customIdentifier: "05221",
  title: "Slab edge at grid C",
  status: "open",
  question: "Confirm the slab edge.",
  dueDate: "2026-11-20",
  createdAt: "2026-11-01T17:00:00Z",
};
const base = {
  rfi: RFI,
  receivedByNyaAt: "2026-11-02T17:00:00Z",
  nyaReviewDue: "2026-11-09",
  attachments: [],
  comments: [],
  activity: [],
  involvement: null,
};

async function open(detail) {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-06T18:00:00Z"));
  const api = { get: vi.fn(async () => detail) };
  render(<RFIDetailPanel open rfiId="r1" row={{ id: "r1", customIdentifier: "05221" }} list={[{ id: "r1" }]}
    api={api} onClose={() => {}} onNavigate={() => {}} lookups={{ people: {} }} />);
  await flush();
}

describe("RFIDetailPanel due chips", () => {
  it("shows overdue chips while the RFI is awaiting NYA", async () => {
    await open({ ...base, nyaAwaiting: true, respondedByNyaAt: null });
    expect(screen.getByText("Overdue by 27 days")).toBeTruthy();
    expect(screen.getByText("Overdue by 16 days")).toBeTruthy();
  });

  it("an open RFI NYA already answered: no overdue chip, 'Answered' under ours", async () => {
    await open({ ...base, nyaAwaiting: false, respondedByNyaAt: "2026-11-05T17:00:00Z" });
    expect(screen.queryByText(/Overdue by/)).toBeNull();
    expect(screen.queryByText(/Due (today|in)/)).toBeNull();
    expect(screen.getByText("Answered 11/05/2026")).toBeTruthy();
  });

  it("open with others (not awaiting, no NYA answer): no chips at all", async () => {
    await open({ ...base, nyaAwaiting: false, respondedByNyaAt: null });
    expect(screen.queryByText(/Overdue by|Due today|Due in|Answered/)).toBeNull();
  });

  it("no awaiting flag (older server / not loaded): no chips", async () => {
    await open({ ...base });
    expect(screen.queryByText(/Overdue by/)).toBeNull();
  });
});
