// @vitest-environment jsdom
// Header "RFIs | Submittals" (submittals plan Task 11): a nav of links, shown only with two
// kinds whose first read is done.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import KindSwitch from "../KindSwitch.jsx";
import { kindHref, switchKinds } from "@/lib/kindLocation";

afterEach(cleanup);

const hrefFor = (k) => kindHref("ucsf", k);

describe("KindSwitch", () => {
  it("is hidden with one kind", () => {
    const { container } = render(<KindSwitch kinds={["rfi"]} value="rfi" hrefFor={hrefFor} />);
    expect(container.innerHTML).toBe("");
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("with two kinds is a nav named Document type, two links, aria-current on the shown one", () => {
    render(<KindSwitch kinds={["rfi", "submittal"]} value="submittal" hrefFor={hrefFor} />);
    const nav = screen.getByRole("navigation", { name: "Document type" });
    const links = nav.querySelectorAll("a");
    expect(links).toHaveLength(2);
    expect([...links].map((a) => a.textContent)).toEqual(["RFIs", "Submittals"]);
    expect(screen.getByRole("link", { name: "Submittals" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "RFIs" }).getAttribute("aria-current")).toBeNull();
    for (const a of links) {
      const href = a.getAttribute("href");
      expect(href).toMatch(/[?&]kind=/);
      expect(href).not.toMatch(/show=/);
    }
    expect(nav.querySelector("[role=radio], [aria-pressed]")).toBeNull();
  });

  it("switches in place on a plain click and keeps the browser's new-tab click", () => {
    const onSwitch = vi.fn();
    render(<KindSwitch kinds={["rfi", "submittal"]} value="rfi" hrefFor={hrefFor} onSwitch={onSwitch} />);
    const link = screen.getByRole("link", { name: "Submittals" });
    const modified = fireEvent.click(link, { ctrlKey: true });
    expect(modified).toBe(true); // not prevented: the browser opens the link
    expect(onSwitch).not.toHaveBeenCalled();
    const plain = fireEvent.click(link);
    expect(plain).toBe(false);
    expect(onSwitch).toHaveBeenCalledWith("submittal");
    fireEvent.click(screen.getByRole("link", { name: "RFIs" }));
    expect(onSwitch).toHaveBeenCalledTimes(1); // the shown kind does nothing
  });

  it("follows the project detail: hidden while the first read runs, shown once it is done", () => {
    const detail = (submittal, extra = {}) => ({ id: "ucsf", itemKinds: ["rfi", "submittal"], ...(submittal ? { kinds: { submittal } } : {}), ...extra });
    const show = (project) => {
      cleanup();
      render(<KindSwitch kinds={switchKinds(project)} value="rfi" hrefFor={hrefFor} />);
      return screen.queryByRole("navigation", { name: "Document type" });
    };
    expect(show(detail({ detailCompleteAt: null, sourceName: "ACC" }))).toBeNull();
    // a first read that ended with warnings still counts once every item was attempted
    expect(show(detail({ detailCompleteAt: "2026-12-06T09:00:00Z", sourceName: "ACC", lastError: "detail_failing" }))).not.toBeNull();
    expect(show(detail(null))).toBeNull();
  });
});
