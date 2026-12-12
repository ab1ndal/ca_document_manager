// @vitest-environment jsdom
// A Files cell's download link: a failure says why in the app's words (ACC disconnected, file
// gone, ...), never one guess for every error.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AccDisconnectedError, NotFoundError } from "@/lib/api";

const fetchRfiFile = vi.fn();
vi.mock("@/lib/attachments", async (orig) => ({ ...(await orig()), fetchRfiFile: (...a) => fetchRfiFile(...a) }));
const { FilesCell } = await import("../FilesPicker.jsx");

afterEach(() => {
  cleanup();
  fetchRfiFile.mockReset();
});

const FILE = { src: "acc", ref: "r1", name: "SSK-01.pdf" };

async function failWith(err) {
  fetchRfiFile.mockRejectedValue(err);
  const onToast = vi.fn();
  render(<FilesCell value={[FILE]} data={{ id: "a" }} context={{ api: {}, onToast }} />);
  fireEvent.click(screen.getByText("SSK-01.pdf"));
  await waitFor(() => expect(onToast).toHaveBeenCalled());
  return onToast.mock.calls[0];
}

describe("FilesCell download failures", () => {
  it("ACC disconnected says so, not 'no longer in ACC'", async () => {
    const [text, tone] = await failWith(new AccDisconnectedError({ error: "acc_disconnected" }));
    expect(text).toBe("ACC is disconnected — downloads need an admin to reconnect.");
    expect(tone).toBe("error");
  });

  it("a file ACC no longer has says that", async () => {
    const [text] = await failWith(new NotFoundError({ error: "not_found" }));
    expect(text).toContain("SSK-01.pdf is no longer in ACC");
  });
});
