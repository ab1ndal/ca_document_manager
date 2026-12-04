import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  normalizeCatalog,
  readCachedFieldCatalog,
  saveCachedFieldCatalog,
  pickerFields,
  resolveColumns,
  isOpaqueId,
  inferType,
  fillFieldTypes,
  legacyPickerFields,
  sourceColumns,
  sourcePickerFields,
  loadFieldSource,
  readCachedFieldSource,
  fieldLabel,
  optionLabel,
  isUnnamed,
  columnHeader,
  unnamedFieldsWarning,
  UNNAMED_FIELD,
  NAME_MISSING_HINT,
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
          { id: OPT2, name: null, label: "Unnamed option 1", unnamed: true, hidden: false },
          { id: OPT3, name: "INC 9", nameSource: "import", hidden: true },
        ],
      },
      {
        key: ZONE, origin: "custom", name: "Zone", nameSource: "import",
        type: "string", valueKind: "text", category: "customAttributes", hidden: true, options: [],
      },
      {
        key: SECRET, origin: "custom", name: null, label: "Unnamed field 1", unnamed: true, nameSource: null,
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
  it("offers every unhidden field and option; unnamed ones under their neutral label", () => {
    const out = pickerFields(normalizeCatalog(rawCatalog()));
    expect(out.map((f) => f.key)).toEqual(["status", "dueDate", INC, SECRET]);
    const inc = out.find((f) => f.key === INC);
    expect(inc).toMatchObject({ label: "Increment", type: "string", category: "customAttributes" });
    expect(inc.unnamed).toBeUndefined();
    expect(inc.options).toEqual([{ key: OPT1, label: "INC 1" }, { key: OPT2, label: "Unnamed option 1" }]);
    expect(out.find((f) => f.key === SECRET)).toMatchObject({ label: "Unnamed field 1", unnamed: true });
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
    expect(out.map((f) => f.key)).toEqual(["dueDate", INC, SECRET, "status"]);
    expect(out[0]).toEqual({ key: "dueDate", label: "Due (per ACC)", type: "date", order: 1, enabled: true });
    expect(out[1]).toMatchObject({ label: "Increment", order: 2, enabled: false, type: "string" });
    expect(out[1].unnamed).toBeUndefined();
    // an unnamed field keeps its column, under the catalog's neutral label, marked unnamed
    expect(out[2]).toMatchObject({ label: "Unnamed field 1", unnamed: true, order: 4 });
    expect(out[3]).toMatchObject({ label: "Status", type: "string" });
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

describe("fillFieldTypes", () => {
  const picker = [
    { key: "createdAt", type: "datetime" },
    { key: "assignedTo", type: "userId" },
    { key: "responses", type: "array[object]" },
  ];

  it("fills missing types from the picker (v1 saved configs have none)", () => {
    const out = fillFieldTypes(
      [{ key: "createdAt", label: "Created At" }, { key: "responses" }, { key: "assignedTo" }],
      picker
    );
    expect(out.map((f) => f.type)).toEqual(["datetime", "array[object]", "userId"]);
  });

  it("picker type wins over a stale saved type; keeps every field; input not mutated", () => {
    const input = [{ key: "createdAt", type: "string" }, { key: INC, label: "Increment", type: "int" }];
    const out = fillFieldTypes(input, picker);
    expect(out[0].type).toBe("datetime");
    expect(out[1]).toEqual({ key: INC, label: "Increment", type: "int" });
    expect(out[0]).not.toBe(input[0]);
  });

  it("infers dates by key without a picker", () => {
    const out = fillFieldTypes([{ key: "dueDate" }, { key: "closedAt" }, { key: "title" }], null);
    expect(out.map((f) => f.type)).toEqual(["date", "datetime", "string"]);
  });
});

describe("field sources", () => {
  // Today's GET /rfis/attributes list (servers without GET /fields).
  const legacyList = () => [
    { key: "customIdentifier", label: "RFI#", type: "string", category: "core" },
    { key: "createdAt", label: "Created At", type: "datetime", category: "dates" },
    {
      key: INC, label: "Increment", type: "string", category: "customAttributes",
      options: [{ key: OPT1, label: "INC 1" }, { key: OPT2, label: OPT2 }],
    },
    { key: SECRET, label: SECRET, type: "string", category: "customAttributes" },
    { key: ZONE, label: "", category: "customAttributes" },
  ];
  const saved = () => [
    { key: "customIdentifier", label: "RFI #", order: 1, enabled: true },
    { key: INC, label: "Increment (saved)", order: 2, enabled: true },
    { key: "createdAt", label: "Created", type: "string", order: 3, enabled: true },
    { key: "receivedByNyaAt", label: "Received by NYA", order: 4, enabled: true },
    { key: SECRET, label: SECRET, order: 5, enabled: true },
    { key: ZONE, order: 6, enabled: true },
  ];
  const allStrings = (x) =>
    x === null || x === undefined ? [] : typeof x === "string" ? [x]
      : Array.isArray(x) ? x.flatMap(allStrings)
        : typeof x === "object" ? Object.values(x).flatMap(allStrings) : [];

  it("legacy picker drops entries labelled with an id or not at all", () => {
    const out = legacyPickerFields(legacyList());
    expect(out.map((f) => f.key)).toEqual(["customIdentifier", "createdAt", INC]);
    expect(out[2].options).toEqual([{ key: OPT1, label: "INC 1" }]);
    expect(legacyPickerFields(null)).toEqual([]);
  });

  it("legacy columns keep today's behaviour: saved labels, all saved fields, picker types", () => {
    const out = sourceColumns(saved(), { legacy: legacyList() });
    expect(out.map((f) => f.key)).toEqual(["customIdentifier", INC, "createdAt", "receivedByNyaAt"]);
    expect(out[0].label).toBe("RFI #");
    expect(out[1].label).toBe("Increment (saved)");
    expect(out[2]).toMatchObject({ label: "Created", type: "datetime" });
    expect(out[3]).toMatchObject({ label: "Received by NYA", type: "datetime" });
    for (const f of out) expect(f.label).not.toMatch(UUID_RE);
  });

  it("catalog source resolves like resolveColumns; null source keeps built-ins only", () => {
    const cat = normalizeCatalog(rawCatalog());
    expect(sourceColumns(saved(), { catalog: cat })).toEqual(resolveColumns(saved(), cat));
    expect(sourceColumns(saved(), null).map((f) => f.key)).toEqual([
      "customIdentifier", "createdAt", "receivedByNyaAt",
    ]);
    expect(sourcePickerFields({ catalog: cat })).toEqual(pickerFields(cat));
    expect(sourcePickerFields(null)).toEqual([]);
  });

  describe("loadFieldSource / readCachedFieldSource", () => {
    let storage;
    beforeEach(() => {
      storage = fakeStorage();
      vi.stubGlobal("localStorage", storage);
    });
    afterEach(() => vi.unstubAllGlobals());

    const notFound = () => Object.assign(new Error("API error 404"), { status: 404 });

    it("uses GET /fields when the server has it, and caches the catalog", async () => {
      const api = { get: vi.fn(async () => rawCatalog(12)) };
      const src = await loadFieldSource(api, "p1", { timeoutMs: 5 });
      expect(api.get).toHaveBeenCalledTimes(1);
      expect(api.get).toHaveBeenCalledWith("/fields?kind=rfi", { timeoutMs: 5 });
      expect(src.catalog.version).toBe(12);
      expect(readCachedFieldSource("p1").catalog.version).toBe(12);
    });

    it("falls back to GET /rfis/attributes when /fields is missing (404)", async () => {
      const api = {
        get: vi.fn(async (path) => {
          if (path.startsWith("/fields")) throw notFound();
          return { attributes: legacyList() };
        }),
      };
      const src = await loadFieldSource(api, "p1");
      expect(api.get.mock.calls.map((c) => c[0])).toEqual(["/fields?kind=rfi", "/rfis/attributes"]);
      expect(src).toEqual({ legacy: legacyList() });
      expect(readCachedFieldSource("p1")).toEqual({ legacy: legacyList() });
      // what the UI renders from it never carries an id
      for (const s of allStrings([
        sourcePickerFields(src).map((f) => [f.label, f.options?.map((o) => o.label)]),
        sourceColumns(saved(), src).map((f) => f.label),
      ])) {
        expect(s).not.toMatch(UUID_RE);
      }
    });

    it("falls back when /fields answers with a wrong shape or another project", async () => {
      for (const reply of [{ nope: 1 }, rawCatalog(3, { projectId: "other" })]) {
        const api = { get: vi.fn(async (path) => (path.startsWith("/fields") ? reply : legacyList())) };
        expect(await loadFieldSource(api, "p1")).toEqual({ legacy: legacyList() });
      }
    });

    it("other /fields errors reject and keep the cache (no legacy call)", async () => {
      saveCachedFieldCatalog("p1", rawCatalog(4));
      const api = { get: vi.fn(async () => { throw Object.assign(new Error("x"), { status: 500 }); }) };
      await expect(loadFieldSource(api, "p1")).rejects.toThrow();
      expect(api.get).toHaveBeenCalledTimes(1);
      expect(readCachedFieldSource("p1").catalog.version).toBe(4);
    });

    it("a bad legacy reply rejects", async () => {
      const api = {
        get: vi.fn(async (path) => {
          if (path.startsWith("/fields")) throw notFound();
          return { x: 1 };
        }),
      };
      await expect(loadFieldSource(api, "p1")).rejects.toThrow();
    });

    it("a saved catalog replaces the cached legacy list; nothing cached -> null", () => {
      expect(readCachedFieldSource("p1")).toBeNull();
      storage.setItem("cadm:p1:fieldTypes", JSON.stringify(legacyList()));
      expect(readCachedFieldSource("p1")).toEqual({ legacy: legacyList() });
      saveCachedFieldCatalog("p1", rawCatalog(2));
      expect(readCachedFieldSource("p1").catalog.version).toBe(2);
      expect(storage._m.has("cadm:p1:fieldTypes")).toBe(false);
    });
  });
});

describe("unnamed fields", () => {
  it("labels: name, else the server's neutral label, else a generic one; never an id", () => {
    expect(fieldLabel({ name: "Zone" })).toBe("Zone");
    expect(fieldLabel({ name: null, label: "Unnamed field 3" })).toBe("Unnamed field 3");
    expect(fieldLabel({ name: SECRET, label: SECRET })).toBe(UNNAMED_FIELD);
    expect(fieldLabel({})).toBe("Unnamed field");
    expect(optionLabel({ name: null, label: "Unnamed option 2" })).toBe("Unnamed option 2");
    expect(optionLabel({ name: OPT1 })).toBe("Unnamed option");
    expect(isUnnamed({ name: "X" })).toBe(false);
    expect(isUnnamed({ name: "X", unnamed: true })).toBe(true);
    expect(isUnnamed({ name: SECRET })).toBe(true);
  });

  it("an older cached catalog without labels still shows unnamed fields, never their ids", () => {
    const old = rawCatalog();
    old.fields = old.fields.map((f) => {
      const copy = { ...f };
      delete copy.label;
      delete copy.unnamed;
      return copy;
    });
    const cols = resolveColumns([{ key: SECRET, label: SECRET, enabled: true }], normalizeCatalog(old));
    expect(cols).toEqual([expect.objectContaining({ key: SECRET, label: "Unnamed field", unnamed: true })]);
  });

  it("column headers are never ids", () => {
    expect(columnHeader({ key: SECRET, label: "Unnamed field 2" })).toBe("Unnamed field 2");
    expect(columnHeader({ key: SECRET })).toBe("Unnamed field");
    expect(columnHeader({ key: SECRET, label: SECRET })).toBe("Unnamed field");
    expect(columnHeader({ key: "title" })).toBe("title");
  });

  it("admin warning from the catalog's unnamedFields count", () => {
    expect(unnamedFieldsWarning(normalizeCatalog(rawCatalog(1, { unnamedFields: 8 })))).toBe(
      "8 ACC fields have no name yet — name them in Project setup → Fields."
    );
    expect(unnamedFieldsWarning(normalizeCatalog(rawCatalog(1, { unnamedFields: 1 })))).toBe(
      "1 ACC field has no name yet — name it in Project setup → Fields."
    );
    expect(unnamedFieldsWarning(normalizeCatalog(rawCatalog(1, { unnamedFields: 0 })))).toBe("");
    expect(unnamedFieldsWarning(normalizeCatalog(rawCatalog()))).toBe("");
    expect(unnamedFieldsWarning(null)).toBe("");
    expect(NAME_MISSING_HINT).toBe("This ACC field has no name yet — an admin can name it in Project setup → Fields.");
  });
});
