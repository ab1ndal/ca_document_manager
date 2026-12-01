import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  normalizeCatalog,
  readCachedFieldCatalog,
  saveCachedFieldCatalog,
  pickerFields,
  resolveColumns,
  isOpaqueId,
  inferType,
} from "../fieldCatalog.js";

const INC = "ba7a05f1-1111-4222-8333-944455556666";
const ZONE = "c0ffee00-aaaa-4bbb-8ccc-dddddddddddd";
const SECRET = "deadbeef-0000-4000-8000-000000000000";
const OPT1 = "75373abc-1111-4222-8333-944455556666";
const OPT2 = "75373abc-2222-4222-8333-944455556666";
const OPT3 = "75373abc-3333-4222-8333-944455556666";

function rawCatalog(version = 42, overrides = {}) {
  return {
    projectId: "p1",
    itemKind: "rfi",
    version,
    fields: [
      {
        key: "status", origin: "builtin", name: "Status", nameSource: "builtin",
        type: "string", valueKind: "options", category: "core", hidden: false,
        options: [
          { id: "open", name: "Open", hidden: false },
          { id: "void", name: "Void", hidden: true },
        ],
      },
      {
        key: "dueDate", origin: "builtin", name: "Due Date", nameSource: "builtin",
        type: "date", valueKind: "date", category: "dates", hidden: false, options: [],
      },
      {
        key: "createdAt", origin: "builtin", name: "Created At", nameSource: "builtin",
        type: "datetime", valueKind: "date", category: "dates", hidden: true, options: [],
      },
      {
        key: INC, origin: "custom", name: "Increment", nameSource: "manual",
        type: "string", valueKind: "options", category: "customAttributes", hidden: false,
        options: [
          { id: OPT1, name: "INC 1", nameSource: "manual", hidden: false },
          { id: OPT2, name: null, hidden: false },
          { id: OPT3, name: "INC 9", nameSource: "import", hidden: true },
        ],
      },
      {
        key: ZONE, origin: "custom", name: "Zone", nameSource: "import",
        type: "string", valueKind: "text", category: "customAttributes", hidden: true, options: [],
      },
      {
        key: SECRET, origin: "custom", name: null, nameSource: null,
        type: "string", valueKind: "unknown", category: "customAttributes", hidden: false, options: [],
      },
    ],
    ...overrides,
  };
}

function fakeStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, v),
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}

const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

describe("isOpaqueId", () => {
  it("matches UUIDs case-insensitively and nothing else", () => {
    expect(isOpaqueId(INC)).toBe(true);
    expect(isOpaqueId(INC.toUpperCase())).toBe(true);
    expect(isOpaqueId("dueDate")).toBe(false);
    expect(isOpaqueId(`x${INC}`)).toBe(false);
    expect(isOpaqueId("")).toBe(false);
    expect(isOpaqueId(null)).toBe(false);
    expect(isOpaqueId(undefined)).toBe(false);
  });
});

describe("inferType", () => {
  it("guesses date kinds from the key name", () => {
    expect(inferType("updatedAt")).toBe("datetime");
    expect(inferType("startDate")).toBe("date");
    expect(inferType("status")).toBe("string");
    expect(inferType("Attachments")).toBe("string");
    expect(inferType(undefined)).toBe("string");
  });
});

describe("normalizeCatalog", () => {
  it("returns null for bad shapes", () => {
    for (const bad of [
      null, undefined, "x", 3, [], {},
      { projectId: "p1", version: 1 },
      { projectId: "p1", version: 1, fields: "no" },
      { projectId: "p1", version: "1", fields: [] },
      { projectId: "p1", version: Number.NaN, fields: [] },
      { version: 1, fields: [] },
    ]) {
      expect(normalizeCatalog(bad)).toBeNull();
    }
  });

  it("keeps projectId, version and well-formed fields", () => {
    const c = normalizeCatalog({ ...rawCatalog(7), fields: [...rawCatalog(7).fields, null, { name: "no key" }] });
    expect(c.projectId).toBe("p1");
    expect(c.version).toBe(7);
    expect(c.fields.map((f) => f.key)).toEqual(["status", "dueDate", "createdAt", INC, ZONE, SECRET]);
  });
});

describe("field catalog cache", () => {
  let storage;
  beforeEach(() => {
    storage = fakeStorage();
    vi.stubGlobal("localStorage", storage);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips per project and drops the old fieldTypes key", () => {
    storage.setItem("cadm:p1:fieldTypes", "[]");
    saveCachedFieldCatalog("p1", rawCatalog(5));
    expect(storage._m.has("cadm:p1:fieldCatalog")).toBe(true);
    expect(storage._m.has("cadm:p1:fieldTypes")).toBe(false);
    const back = readCachedFieldCatalog("p1");
    expect(back.version).toBe(5);
    expect(back.fields).toHaveLength(6);
    expect(readCachedFieldCatalog("p2")).toBeNull();
  });

  it("an older version never overwrites a newer one", () => {
    saveCachedFieldCatalog("p1", rawCatalog(10));
    saveCachedFieldCatalog("p1", rawCatalog(9));
    expect(readCachedFieldCatalog("p1").version).toBe(10);
    saveCachedFieldCatalog("p1", rawCatalog(11));
    expect(readCachedFieldCatalog("p1").version).toBe(11);
  });

  it("ignores bad input and a corrupt cache", () => {
    saveCachedFieldCatalog("p1", { nope: true });
    expect(storage._m.has("cadm:p1:fieldCatalog")).toBe(false);
    storage.setItem("cadm:p1:fieldCatalog", "{not json");
    expect(readCachedFieldCatalog("p1")).toBeNull();
    saveCachedFieldCatalog("p1", rawCatalog(1));
    expect(readCachedFieldCatalog("p1").version).toBe(1);
  });

  it("a cached catalog for another project is not used", () => {
    storage.setItem("cadm:p1:fieldCatalog", JSON.stringify(rawCatalog(3, { projectId: "other" })));
    expect(readCachedFieldCatalog("p1")).toBeNull();
  });

  it("storage errors are swallowed", () => {
    vi.stubGlobal("localStorage", {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("full"); },
      removeItem: () => { throw new Error("blocked"); },
    });
    expect(() => saveCachedFieldCatalog("p1", rawCatalog(1))).not.toThrow();
    expect(readCachedFieldCatalog("p1")).toBeNull();
  });
});

describe("pickerFields", () => {
  it("offers visible fields only, with named, unhidden options", () => {
    const out = pickerFields(normalizeCatalog(rawCatalog()));
    expect(out.map((f) => f.key)).toEqual(["status", "dueDate", INC]);
    const inc = out.find((f) => f.key === INC);
    expect(inc).toMatchObject({ label: "Increment", type: "string", category: "customAttributes" });
    expect(inc.options).toEqual([{ key: OPT1, label: "INC 1" }]);
    expect(out[0].options).toEqual([{ key: "open", label: "Open" }]);
    expect(out[1]).toEqual({ key: "dueDate", label: "Due Date", type: "date", category: "dates" });
  });

  it("no catalog -> no picker fields; no label is ever an id", () => {
    expect(pickerFields(null)).toEqual([]);
    const labels = pickerFields(normalizeCatalog(rawCatalog())).flatMap((f) => [
      f.label, ...(f.options || []).map((o) => o.label),
    ]);
    for (const l of labels) expect(l).not.toMatch(UUID_RE);
  });
});

describe("resolveColumns", () => {
  const saved = () => [
    { key: "dueDate", label: "Due (per ACC)", type: "string", order: 1, enabled: true },
    { key: INC, label: "Old increment name", order: 2, enabled: false },
    { key: ZONE, label: "Zone", order: 3, enabled: true },
    { key: SECRET, label: "Mystery", order: 4, enabled: true },
    { key: "gone", label: "Gone", order: 5, enabled: true },
    { key: "createdAt", label: "Created", order: 6, enabled: true },
    { key: "status", order: 7, enabled: true },
  ];

  it("follows catalog names for custom fields and keeps built-in saved labels", () => {
    const input = saved();
    const copy = JSON.parse(JSON.stringify(input));
    const out = resolveColumns(input, normalizeCatalog(rawCatalog()));
    expect(out.map((f) => f.key)).toEqual(["dueDate", INC, "status"]);
    expect(out[0]).toEqual({ key: "dueDate", label: "Due (per ACC)", type: "date", order: 1, enabled: true });
    expect(out[1]).toMatchObject({ label: "Increment", order: 2, enabled: false, type: "string" });
    expect(out[2]).toMatchObject({ label: "Status", type: "string" });
    expect(input).toEqual(copy); // the saved config is not mutated
  });

  it("type falls back to the saved type, then the key-name guess", () => {
    const cat = normalizeCatalog(rawCatalog());
    cat.fields = cat.fields.map((f) => (f.key === "dueDate" ? { ...f, type: undefined } : f));
    expect(resolveColumns([{ key: "dueDate", label: "Due", type: "int" }], cat)[0].type).toBe("int");
    expect(resolveColumns([{ key: "dueDate", label: "Due" }], cat)[0].type).toBe("date");
  });

  it("without a catalog drops UUID-keyed fields and keeps built-ins with saved labels", () => {
    const out = resolveColumns(saved(), null);
    expect(out.map((f) => f.key)).toEqual(["dueDate", "gone", "createdAt", "status"]);
    expect(out[0]).toMatchObject({ label: "Due (per ACC)", type: "string" });
    expect(out[2]).toMatchObject({ label: "Created", type: "datetime" });
    for (const f of out) {
      expect(f.key).not.toMatch(UUID_RE);
      expect(f.label ?? "").not.toMatch(UUID_RE);
    }
  });

  it("handles missing saved fields", () => {
    expect(resolveColumns(null, null)).toEqual([]);
    expect(resolveColumns(undefined, normalizeCatalog(rawCatalog()))).toEqual([]);
  });
});
