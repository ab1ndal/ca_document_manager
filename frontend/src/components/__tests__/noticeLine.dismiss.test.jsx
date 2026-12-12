// @vitest-environment jsdom
// NoticeLine in the compact layout: dismissible for the browser session (per project and the
// notices shown); a different notice shows again.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import NoticeLine from "../NoticeLine.jsx";

const ONE = [{ key: "unlisted", text: "1 RFI NYA took part in isn't in any view." }];
const TWO = [{ key: "unlisted", text: "2 RFIs NYA took part in aren't in any view." }];
const hide = () => screen.getByRole("button", { name: "Hide these notices for this session" });

beforeEach(() => window.sessionStorage.clear());
afterEach(cleanup);

describe("NoticeLine dismiss", () => {
  it("hides the line and stays hidden for the same notices in this session", () => {
    render(<NoticeLine notices={ONE} dismissKey="p1" />);
    fireEvent.click(hide());
    expect(screen.queryByText(ONE[0].text)).toBeNull();
    cleanup();
    render(<NoticeLine notices={ONE} dismissKey="p1" />);
    expect(screen.queryByText(ONE[0].text)).toBeNull();
  });

  it("other notices, or another project, show again", () => {
    const { rerender } = render(<NoticeLine notices={ONE} dismissKey="p1" />);
    fireEvent.click(hide());
    rerender(<NoticeLine notices={TWO} dismissKey="p1" />);
    expect(screen.getByText(TWO[0].text)).toBeTruthy();
    cleanup();
    render(<NoticeLine notices={ONE} dismissKey="p2" />);
    expect(screen.getByText(ONE[0].text)).toBeTruthy();
  });

  it("tells the caller once hidden, so focus can move off the removed ✕", () => {
    const onDismissed = vi.fn();
    render(<NoticeLine notices={ONE} dismissKey="p1" onDismissed={onDismissed} />);
    fireEvent.click(hide());
    expect(onDismissed).toHaveBeenCalledTimes(1);
  });

  it("without a dismissKey there is nothing to hide it with", () => {
    render(<NoticeLine notices={ONE} />);
    expect(screen.queryByRole("button", { name: "Hide these notices for this session" })).toBeNull();
  });
});
