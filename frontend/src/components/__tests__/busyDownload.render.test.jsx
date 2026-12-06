// @vitest-environment jsdom
// A busy download (503 busy) is a warning that says when to retry, never the red error.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ApiError } from "@/lib/api";
import { DownloadCell } from "../RFITable.jsx";
import { DownloadMessage } from "../RFIDetailPanel.jsx";

afterEach(cleanup);

const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

function cell(error) {
  const onToast = vi.fn();
  const api = { blob: vi.fn(() => Promise.reject(error)), post: vi.fn(() => Promise.reject(error)) };
  render(<DownloadCell value="urn:f" data={{ id: "r1", customIdentifier: "05221" }}
    context={{ api, onToast, canDownload: true }} />);
  return onToast;
}

describe("busy downloads", () => {
  it("the table's zip download shows a warning toast for busy", async () => {
    const onToast = cell(new ApiError(503, { error: "busy", retryAfter: 20 }));
    fireEvent.click(screen.getByRole("button"));
    await flush();
    expect(onToast).toHaveBeenCalledWith(
      "Downloads are busy right now. Try RFI 05221 again in about 20 seconds.", "warning");
  });

  it("other failures stay errors", async () => {
    const onToast = cell(new ApiError(502, {}));
    fireEvent.click(screen.getByRole("button"));
    await flush();
    expect(onToast).toHaveBeenCalledWith("Couldn't download 05221.", "error");
  });

  it("the detail panel's busy message is a status, not an alert", () => {
    render(<DownloadMessage message={{ text: "Downloads are busy right now.", tone: "warning" }} />);
    expect(screen.getByRole("status").textContent).toBe("Downloads are busy right now.");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
