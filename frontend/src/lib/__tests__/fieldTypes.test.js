import { describe, it, expect, afterEach, vi } from "vitest";
import { withFieldTypes, inferType, readCachedCatalog, saveCachedCatalog } from "../fieldTypes.js";

describe("withFieldTypes", () => {
  const catalog = [
    { key: "createdAt", type: "datetime" },
    { key: "assignedTo", type: "userId" },
    { key: "responses", type: "array[object]" },
  ];

  it("fills missing types from the catalog (v1 saved configs have none)", () => {
    const out = withFieldTypes(
      [{ key: "createdAt", label: "Created At" }, { key: "responses" }, { key: "assignedTo" }],
      catalog
    );
    expect(out.map((f) => f.type)).toEqual(["datetime", "array[object]", "userId"]);
  });

  it("catalog type wins over a stale saved type; input not mutated", () => {
    const input = [{ key: "createdAt", type: "string" }, { key: "custom", type: "int" }];
    const out = withFieldTypes(input, catalog);
    expect(out[0].type).toBe("datetime");
    expect(out[1].type).toBe("int");
    expect(out[0]).not.toBe(input[0]);
  });

  it("infers dates by key when the catalog is not loaded yet", () => {
    const out = withFieldTypes([{ key: "dueDate" }, { key: "closedAt" }, { key: "title" }], null);
    expect(out.map((f) => f.type)).toEqual(["date", "datetime", "string"]);
  });
});

describe("inferType", () => {
  it("treats *At and *Date keys as datetime", () => {
    expect(inferType("updatedAt")).toBe("datetime");
    expect(inferType("startDate")).toBe("date");
    expect(inferType("status")).toBe("string");
    expect(inferType("Attachments")).toBe("string");
  });
});

describe("field catalog cache", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is keyed by project", () => {
    const m = new Map();
    vi.stubGlobal("localStorage", {
      getItem: (k) => (m.has(k) ? m.get(k) : null),
      setItem: (k, v) => m.set(k, v),
    });
    saveCachedCatalog("A", [{ key: "x", type: "int" }]);
    expect(m.has("cadm:A:fieldTypes")).toBe(true);
    expect(readCachedCatalog("A")).toEqual([{ key: "x", type: "int" }]);
    expect(readCachedCatalog("B")).toBeNull();
  });
});
