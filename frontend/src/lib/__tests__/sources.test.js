import { describe, it, expect } from "vitest";
import { DEFAULT_SOURCE, SOURCES, findSource, isPickable, knownSource, projectSource } from "../sources.js";
import { activeSection, pageSections, railWarning } from "../setupRail.js";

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

  it("marks the first section in the band, else keeps the previous one", () => {
    const order = ["details", "acc", "people"];
    expect(activeSection(order, new Set(["people", "acc"]))).toBe("acc");
    expect(activeSection(order, new Set(), "acc")).toBe("acc");
    expect(activeSection(order, new Set())).toBeNull();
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
});
