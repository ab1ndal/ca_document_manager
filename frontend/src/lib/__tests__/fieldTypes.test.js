import { describe, it, expect } from "vitest";
import { withFieldTypes, inferType } from "../fieldTypes.js";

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

  it("keeps an explicit type and does not mutate input", () => {
    const input = [{ key: "createdAt", type: "string" }];
    const out = withFieldTypes(input, catalog);
    expect(out[0].type).toBe("string");
    expect(out[0]).not.toBe(input[0]);
  });

  it("infers dates by key when the catalog is not loaded yet", () => {
    const out = withFieldTypes([{ key: "dueDate" }, { key: "closedAt" }, { key: "title" }], null);
    expect(out.map((f) => f.type)).toEqual(["datetime", "datetime", "string"]);
  });
});

describe("inferType", () => {
  it("treats *At and *Date keys as datetime", () => {
    expect(inferType("updatedAt")).toBe("datetime");
    expect(inferType("startDate")).toBe("datetime");
    expect(inferType("status")).toBe("string");
    expect(inferType("Attachments")).toBe("string");
  });
});
