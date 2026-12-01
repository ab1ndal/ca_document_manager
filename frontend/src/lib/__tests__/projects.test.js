import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  can,
  pickProjectId,
  readLastProject,
  readLocation,
  saveLastProject,
  writeLocation,
} from "../projects.js";

const P = (id, permissions = ["view"]) => ({ id, name: `Name ${id}`, status: "active", permissions });

describe("pickProjectId", () => {
  const projects = [P("a"), P("b"), P("c")];

  it("uses the URL project when it is visible", () => {
    expect(pickProjectId(projects, "b", "c")).toBe("b");
  });
  it("falls back to the stored project when the URL one is not visible", () => {
    expect(pickProjectId(projects, "hidden", "c")).toBe("c");
    expect(pickProjectId(projects, null, "c")).toBe("c");
  });
  it("falls back to the first project when neither is visible", () => {
    expect(pickProjectId(projects, "x", "y")).toBe("a");
    expect(pickProjectId(projects, null, null)).toBe("a");
  });
  it("is null without projects", () => {
    expect(pickProjectId([], "a", "a")).toBeNull();
    expect(pickProjectId(null, "a", "a")).toBeNull();
  });
});

describe("can", () => {
  it("reads the project's permissions", () => {
    const p = P("a", ["view", "export", "decide"]);
    expect(can(p, "decide")).toBe(true);
    expect(can(p, "connect")).toBe(false);
  });
  it("is false without a project or permissions", () => {
    expect(can(null, "view")).toBe(false);
    expect(can({ id: "a" }, "view")).toBe(false);
  });
});

describe("location", () => {
  let replaceState;
  const setUrl = (search) => {
    vi.stubGlobal("window", {
      location: { href: `https://app.example/${search}`, pathname: "/", search, hash: "" },
      history: { replaceState },
    });
  };
  beforeEach(() => {
    replaceState = vi.fn();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads project and page from the query string", () => {
    setUrl("?project=p-1&page=setup");
    expect(readLocation()).toEqual({ projectId: "p-1", page: "setup" });
    setUrl("");
    expect(readLocation()).toEqual({ projectId: null, page: null });
  });

  it("writes with replaceState, keeping other params and dropping an empty page", () => {
    setUrl("?project=old&page=setup&x=1");
    writeLocation({ projectId: "new one", page: null });
    const url = replaceState.mock.calls[0][2];
    const params = new URLSearchParams(url.split("?")[1]);
    expect(params.get("project")).toBe("new one");
    expect(params.has("page")).toBe(false);
    expect(params.get("x")).toBe("1");
  });
});

describe("last project", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips under cadm:lastProject", () => {
    const m = new Map();
    vi.stubGlobal("localStorage", {
      getItem: (k) => (m.has(k) ? m.get(k) : null),
      setItem: (k, v) => m.set(k, v),
    });
    expect(readLastProject()).toBeNull();
    saveLastProject("p-1");
    expect(m.get("cadm:lastProject")).toBe("p-1");
    expect(readLastProject()).toBe("p-1");
  });

  it("never throws when storage fails", () => {
    const boom = () => { throw new Error("blocked"); };
    vi.stubGlobal("localStorage", { getItem: boom, setItem: boom });
    expect(readLastProject()).toBeNull();
    expect(() => saveLastProject("p")).not.toThrow();
  });
});
