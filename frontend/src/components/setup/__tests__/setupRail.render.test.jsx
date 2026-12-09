// @vitest-environment jsdom
// The setup rail: progress, the steps (current one marked), links that move focus to their
// section, "Make project active", "On this page" with scroll-spy, the after-setup mode and
// the narrow screens' sheet (focus back on its button).
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import SetupRail from "../SetupRail.jsx";
import { checklistSteps } from "@/lib/setupChecklist";
import { pageSections } from "@/lib/setupRail";

const project = (over = {}) => ({
  id: "p1",
  status: "setup",
  source: "acc",
  itemKinds: ["rfi"],
  permissions: ["view", "manage_members", "manage_project", "connect"],
  connection: { connected: true, accountName: "Jo Doe" },
  platformProject: { name: "Main Hospital ACC" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00" },
  ...over,
});
const pm = { role: "pm" };
const DONE = {
  detailReady: true,
  members: [pm],
  missingNames: 0,
  views: { rfi: [{ name: "All RFIs" }] },
  checks: { rfi: { ok: true } },
  reviewTimes: { rfi: { days: 5, unit: "business", saved: true } },
  imports: { rfi: false },
};
const stepsFor = (over = {}) => checklistSteps({ project: project(), ...DONE, ...over });
const SECTIONS = pageSections(["details", "acc", "people", "views"]);

function Page({ children }) {
  return (
    <>
      {children}
      {["details", "acc", "connection", "people", "views", "fields", "document-types", "acc-project"].map((id) => (
        <section key={id} id={id} tabIndex={-1} aria-label={id} />
      ))}
    </>
  );
}

function renderRail(props = {}) {
  const api = { patch: vi.fn().mockResolvedValue({ status: "active" }) };
  const onActivated = vi.fn().mockResolvedValue(undefined);
  const onToast = vi.fn();
  render(
    <Page>
      <SetupRail api={api} steps={stepsFor()} sections={SECTIONS} onActivated={onActivated} onToast={onToast} {...props} />
    </Page>
  );
  const rail = screen.getByRole("navigation", { name: "Project setup" });
  return { api, onActivated, onToast, rail };
}

let observers;
beforeEach(() => {
  Element.prototype.scrollIntoView = function scrollIntoView() {};
  observers = [];
  window.IntersectionObserver = class {
    constructor(cb, opts) {
      this.cb = cb;
      this.opts = opts;
      this.els = [];
      observers.push(this);
    }
    observe(el) {
      this.els.push(el);
    }
    disconnect() {}
  };
});
afterEach(() => {
  cleanup();
  delete window.IntersectionObserver;
});

describe("SetupRail", () => {
  it("shows progress as text and a progress bar", () => {
    const { rail } = renderRail({ steps: stepsFor({ members: [{ role: "staff" }] }) });
    expect(rail.textContent).toMatch(/6 of 7 done/);
    const bar = within(rail).getByRole("progressbar", { name: "Setup progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("6");
    expect(bar.getAttribute("aria-valuemax")).toBe("7");
    expect(bar.firstChild.className).toMatch(/motion-reduce:transition-none/);
  });

  it("marks the first open step as current, and only it", () => {
    const { rail } = renderRail({ steps: stepsFor({ members: [{ role: "staff" }], views: { rfi: [] } }) });
    const current = within(rail).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "step");
    expect(current).toHaveLength(1);
    expect(current[0].textContent).toMatch(/Add a PM/);
  });

  it("every step links to its section and moves focus there", () => {
    const { rail } = renderRail();
    const steps = within(within(rail).getByRole("list", { name: "Setup steps" }).parentElement).getAllByRole("listitem");
    expect(steps).toHaveLength(9);
    const link = within(rail).getByRole("link", { name: /Choose the ACC project/ });
    expect(link.getAttribute("href")).toBe("#acc-project");
    fireEvent.click(link);
    expect(document.activeElement.id).toBe("acc-project");
  });

  it("enables Make project active once every required step is done; activates with the status PATCH", async () => {
    const { rail, api, onActivated, onToast } = renderRail();
    const button = within(rail).getByRole("button", { name: "Make project active" });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(onActivated).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("", { status: "active" }, expect.objectContaining({ timeoutMs: expect.any(Number) }));
    expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/active/i), "success");
  });

  it("keeps it disabled, with the hint, while a required step is open or checking", () => {
    const { rail } = renderRail({ steps: stepsFor({ checks: undefined }) });
    const button = within(rail).getByRole("button", { name: "Make project active" });
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute("aria-describedby")).textContent).toMatch(/Finish steps 1–7 first/);
  });

  it("shows a failed activation in the rail", async () => {
    const api = { patch: vi.fn().mockRejectedValue(new Error("boom")) };
    const { rail } = renderRail({ api });
    fireEvent.click(within(rail).getByRole("button", { name: "Make project active" }));
    expect(await within(rail).findByRole("alert")).toBeTruthy();
  });

  it("lists the page's sections and marks the one in view", () => {
    const { rail } = renderRail();
    const nav = within(rail).getByText("On this page").parentElement;
    const labels = (el) => within(el).getAllByRole("link").map((a) => a.querySelector("span:not(.sr-only)").textContent);
    expect(labels(nav)).toEqual(["Details", "ACC", "People", "Views"]);
    // under short headings, in page order
    expect(within(nav).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Connect", "Team", "Views and rules"]);
    const spy = observers.at(-1);
    expect(spy.opts.rootMargin).toBe("0px 0px -60% 0px");
    const people = document.getElementById("people");
    act(() => spy.cb([{ target: people, isIntersecting: true }]));
    expect(within(nav).getByRole("link", { name: /^People/ }).getAttribute("aria-current")).toBe("location");
    expect(within(nav).getByRole("link", { name: /^Details/ }).getAttribute("aria-current")).toBeNull();
  });

  it("after setup: no progress or button, the sections and a warning row when something needs action", () => {
    const { rail } = renderRail({ steps: null, warning: { text: "ACC disconnected. Reconnect it to keep syncing.", target: "connection" } });
    expect(within(rail).queryByRole("progressbar")).toBeNull();
    expect(within(rail).queryByRole("button", { name: "Make project active" })).toBeNull();
    expect(within(rail).getByText("On this page")).toBeTruthy();
    const warning = within(rail).getByRole("link", { name: /ACC disconnected/ });
    fireEvent.click(warning);
    expect(document.activeElement.id).toBe("connection");
  });

  it("says an unknown source in words", () => {
    const { rail } = renderRail({ unknownSource: true });
    expect(rail.textContent).toMatch(/This project's source isn't supported by this version of the app/);
  });
});

describe("SetupRail on narrow screens", () => {
  it("opens the steps in a sheet; Escape closes it and returns focus to the button", async () => {
    renderRail();
    const open = screen.getByRole("button", { name: "Steps" });
    expect(open.parentElement.textContent).toMatch(/Setup: 7 of 7 done/);
    open.focus();
    fireEvent.click(open);
    const sheet = await screen.findByRole("dialog", { name: "Set up this project" });
    expect(within(sheet).getByRole("button", { name: "Make project active" })).toBeTruthy();
    fireEvent.keyDown(sheet, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(open));
  });

  it("picking a step closes the sheet, then moves focus to the section", async () => {
    renderRail();
    fireEvent.click(screen.getByRole("button", { name: "Steps" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("link", { name: /Add a PM/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement.id).toBe("people"));
  });

  it("after setup the bar offers On this page", () => {
    renderRail({ steps: null });
    expect(screen.getByRole("button", { name: "On this page" })).toBeTruthy();
  });

  describe("the rail's link target (#setup-checklist)", () => {
    const narrow = (matches) => {
      window.matchMedia = vi.fn(() => ({ matches, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    };
    afterEach(() => {
      delete window.matchMedia;
      window.history.replaceState({}, "", "/");
    });

    it("lg and wider: the rail's heading carries it", () => {
      narrow(true);
      renderRail();
      expect(document.getElementById("setup-checklist").tagName).toBe("H2");
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("below lg: the bar's button carries it, and a link to it opens the sheet", async () => {
      narrow(false);
      renderRail();
      const target = document.getElementById("setup-checklist");
      expect(target).toBe(screen.getByRole("button", { name: "Steps" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      act(() => {
        window.history.replaceState({}, "", "/#setup-checklist");
        window.dispatchEvent(new HashChangeEvent("hashchange"));
      });
      expect(await screen.findByRole("dialog", { name: "Set up this project" })).toBeTruthy();
    });

    it("below lg, opened with #setup-checklist: the sheet opens at once", async () => {
      narrow(false);
      window.history.replaceState({}, "", "/#setup-checklist");
      // (not renderRail: the open sheet hides the rest of the page from the accessibility tree)
      render(
        <Page>
          <SetupRail api={{ patch: vi.fn() }} steps={stepsFor()} sections={SECTIONS} />
        </Page>
      );
      expect(await screen.findByRole("dialog", { name: "Set up this project" })).toBeTruthy();
    });
  });
});

describe("SetupRail scroll-spy", () => {
  it("observes again when the list of sections changes", () => {
    const api = { patch: vi.fn() };
    const { rerender } = render(
      <Page>
        <SetupRail api={api} steps={null} sections={pageSections(["details", "acc"])} />
      </Page>
    );
    const first = observers.at(-1);
    expect(first.els.map((e) => e.id)).toEqual(["details", "acc"]);
    rerender(
      <Page>
        <SetupRail api={api} steps={null} sections={pageSections(["details", "acc", "fields"])} />
      </Page>
    );
    expect(observers.at(-1)).not.toBe(first);
    expect(observers.at(-1).els.map((e) => e.id)).toEqual(["details", "acc", "fields"]);
  });

  it("marks each section's setup status in words, and sets Delete project apart", () => {
    const steps = [
      { key: "connect", title: "Connect ACC", target: "connection", state: "done", text: "" },
      { key: "platform", title: "Choose", target: "acc-project", state: "done", text: "" },
      { key: "pm", title: "Add a PM", target: "people", state: "todo", text: "" },
      { key: "views", title: "Views", target: "views", state: "unknown", text: "" },
    ];
    const { container } = render(
      <SetupRail api={{}} steps={steps} sections={pageSections(["details", "acc", "people", "views", "delete-project"])} />
    );
    const rail = container.querySelector("aside");
    const nav = within(rail).getByText("On this page").parentElement;
    expect(within(nav).getByRole("link", { name: "ACC, done" })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "People, to do" })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "Views, needs attention" })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "Details" })).toBeTruthy();
    const del = within(nav).getByRole("link", { name: "Delete project" });
    expect(del.className).toMatch(/text-rose-700/);
    expect(within(nav).getByRole("heading", { name: "Project" }).parentElement.className).toMatch(/border-t/);
  });
});
