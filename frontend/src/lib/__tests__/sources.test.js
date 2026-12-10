// @vitest-environment jsdom
import { describe, it, expect } from "vitest";
import { DEFAULT_SOURCE, SOURCES, findSource, isPickable, knownSource, projectSource } from "../sources.js";
import { pageSections, railWarning, sectionAt, sectionOf } from "../setupRail.js";

describe("sources", () => {
  it("lists ACC (pickable), then Procore, Email / PDF, Excel log as coming later", () => {
    expect(SOURCES.map((s) => [s.name, s.available])).toEqual([
      ["Autodesk Construction Cloud (ACC)", true],
      ["Procore", false],
      ["Email / PDF", false],
      ["Excel log", false],
    ]);
    expect(DEFAULT_SOURCE).toBe("acc");
    expect(isPickable("acc")).toBe(true);
    expect(isPickable("procore")).toBe(false);
    expect(isPickable("nope")).toBe(false);
    expect(findSource("acc").steps).toEqual(["connect", "platform"]);
  });

  it("reads a project's source from source, else connector, else ACC (older server)", () => {
    expect(projectSource({ source: "procore", connector: "acc" })).toBe("procore");
    expect(projectSource({ connector: "acc" })).toBe("acc");
    expect(projectSource({})).toBe("acc");
    expect(projectSource(null)).toBe("acc");
  });

  it("knows only sources this app can set up", () => {
    expect(knownSource({ source: "acc" })?.id).toBe("acc");
    expect(knownSource({ source: "procore" })).toBeNull();
    expect(knownSource({ source: "something-new" })).toBeNull();
  });
});

describe("setup rail helpers", () => {
  it("keeps the page order of the sections shown", () => {
    expect(pageSections(["views", "details", "people", "not-a-section"]).map((s) => s.id)).toEqual(["details", "people", "views"]);
    expect(pageSections(new Set(["acc"])).map((s) => s.label)).toEqual(["ACC"]);
  });

  it("marks the last section whose top passed the reading line (30% down)", () => {
    const box = (id, top, h = 500) => ({ id, top, bottom: top + h });
    // viewport 1000 px: line at 300
    expect(sectionAt([box("details", -800), box("acc", 250), box("people", 900)], 1000)).toBe("acc");
    expect(sectionAt([box("details", -800), box("acc", 350), box("people", 900)], 1000)).toBe("details");
    // above the first section's top: the first one
    expect(sectionAt([box("details", 400), box("acc", 1200)], 1000)).toBe("details");
    // a section missing from the page is skipped
    expect(sectionAt([null, box("acc", 0)], 1000)).toBe("acc");
    expect(sectionAt([null, null], 1000)).toBeNull();
  });

  it("at the bottom of the page marks the last section on screen", () => {
    const box = (id, top, h) => ({ id, top, bottom: top + h });
    const boxes = [box("views", -600, 900), box("project-status", 500, 200), box("delete-project", 750, 150)];
    expect(sectionAt(boxes, 1000)).toBe("views");
    expect(sectionAt(boxes, 1000, true)).toBe("delete-project");
  });

  it("finds the section holding a step's target", () => {
    document.body.innerHTML = '<section id="acc"><div><div id="connection"></div></div></section><div id="loose"></div>';
    expect(sectionOf("acc", ["acc"])).toBe("acc");
    expect(sectionOf("connection", ["details", "acc"])).toBe("acc");
    expect(sectionOf("loose", ["acc"])).toBeNull();
    expect(sectionOf("missing", ["acc"])).toBeNull();
    document.body.innerHTML = "";
  });

  it("warns on an active project whose ACC connection is gone, in words", () => {
    expect(railWarning({ status: "active", connection: { connected: false } })).toEqual({
      text: "ACC disconnected. Reconnect it to keep syncing.",
      target: "connection",
    });
    expect(railWarning({ status: "active", connection: { connected: true } })).toBeNull();
    expect(railWarning({ status: "setup", connection: { connected: false } })).toBeNull();
    expect(railWarning({ status: "archived", connection: { connected: false } })).toBeNull();
  });

  it("warns when an enabled kind's sync fails (the status line's words), never for a kind that is off", () => {
    const failing = { lastIncrementalSuccessAt: "2026-12-08T17:00:00Z", lastError: "acc_disconnected" };
    expect(railWarning({ status: "active", connection: { connected: true }, itemKinds: ["rfi", "submittal"],
      sync: { lastIncrementalSuccessAt: "2026-12-08T17:00:00Z" }, kinds: { submittal: failing } })).toEqual({
      text: "Submittals: sync failing. The ACC connection has expired — reconnect to resume syncing.",
      target: "sync-status",
    });
    expect(railWarning({ status: "active", connection: { connected: true }, itemKinds: ["submittal"],
      sync: failing, kinds: { submittal: { lastFullSuccessAt: "2026-12-08T10:00:00Z" } } })).toBeNull();
  });
});
