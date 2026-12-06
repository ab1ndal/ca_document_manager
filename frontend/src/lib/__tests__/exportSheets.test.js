import { describe, it, expect } from "vitest";
import { buildSheets, exportFileName, highlightedNote, highlightedOnly } from "../exportSheets.js";
import { normalizeCatalog, resolveColumns } from "../fieldCatalog.js";

describe("buildSheets with catalog-resolved columns", () => {
  const INC = "ba7a05f1-1111-4222-8333-944455556666";
  const ZONE = "c0ffee00-aaaa-4bbb-8ccc-dddddddddddd";
  const catalog = normalizeCatalog({
    projectId: "p1",
    itemKind: "rfi",
    version: 3,
    fields: [
      { key: "customIdentifier", origin: "builtin", name: "RFI #", type: "string", category: "core", hidden: false },
      { key: INC, origin: "custom", name: "Increment (renamed)", type: "string", category: "customAttributes", hidden: false },
      { key: ZONE, origin: "custom", name: "Zone", type: "string", category: "customAttributes", hidden: true },
    ],
  });
  const saved = [
    { key: "customIdentifier", label: "RFI#", enabled: true, order: 1 },
    { key: INC, label: "Increment", enabled: true, order: 2 },
    { key: ZONE, label: "Zone", enabled: true, order: 3 },
  ];

  it("carries the catalog name of a renamed custom field and skips a hidden one", () => {
    const [included] = buildSheets({ items: [] }, resolveColumns(saved, catalog), { view: "INC 3" });
    const headers = included.columns.map((c) => c.header);
    expect(headers.slice(0, 2)).toEqual(["RFI#", "Increment (renamed)"]);
    expect(included.columns.map((c) => c.key)).not.toContain(ZONE);
    for (const h of headers) expect(h).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/i);
  });
});

const fields = [
  { key: "title", label: "Title", type: "string", enabled: true, order: 2 },
  { key: "customIdentifier", label: "RFI#", type: "string", enabled: true, order: 1 },
  { key: "question", label: "Question", type: "string", enabled: false, order: 3 },
];
const base = {
  view: "INC 3",
  generatedAt: "2026-03-01T09:00:00Z",
  items: [{ id: "1", title: "T", customIdentifier: "R1", matchedBy: "inc", newState: "new" }],
  review: [],
  rejected: [],
  warnings: ["ACC disconnected"],
  sync: { running: false, lastIncrementalSuccessAt: null, lastFullSuccessAt: null, lastError: "boom", stale: true },
  counts: { items: 1, review: 0, rejected: 0, new: 1, updated: 0 },
};

describe("buildSheets", () => {
  it("two sheets when review empty", () => {
    const s = buildSheets(base, fields, { view: "INC 3", q: "x", exportedAt: "2026-03-02T00:00:00Z" });
    expect(s.map((x) => x.name)).toEqual(["Included", "About"]);
    expect(s[0].columns.map((c) => c.header)).toEqual(["RFI#", "Title", "New/Updated"]);
    expect(s[0].columns.every((c) => c.type)).toBe(true);
    expect(s[0].rows[0].newState).toBe("New");
  });

  it("three sheets with Reason when review non-empty; About carries warnings", () => {
    const d = { ...base, review: [{ id: "2", title: "U", customIdentifier: "R2", reason: "no dropdown" }] };
    const s = buildSheets(d, fields, { view: "INC 3", q: "" });
    expect(s.map((x) => x.name)).toEqual(["Included", "Needs review", "About"]);
    expect(s[1].columns.map((c) => c.header)).toContain("Reason");
    const about = s[2].rows;
    expect(about).toContainEqual({ item: "Warning", value: "ACC disconnected" });
    expect(about.find((r) => r.item === "View").value).toBe("INC 3");
    expect(about.find((r) => r.item === "Data generated at").value).toBe("03/01/2026 1:00 AM PT");
  });

  it("words the sync error code instead of exporting it", () => {
    const d = { ...base, sync: { ...base.sync, lastError: "sync_failed" } };
    const about = buildSheets(d, fields, {}).at(-1).rows;
    const value = about.find((r) => r.item === "Sync last error").value;
    expect(value).toMatch(/didn't finish/);
    expect(value).not.toMatch(/sync_failed/);
    const none = buildSheets({ ...base, sync: { ...base.sync, lastError: null } }, fields, {}).at(-1).rows;
    expect(none.find((r) => r.item === "Sync last error").value).toBe("");
  });

  it("rows carry readable status and reason labels", () => {
    const d = {
      ...base,
      items: [{ id: "1", status: "openRev1", matchedBy: "type, title~INC3x" }],
      review: [{ id: "2", status: "answered", matchedBy: "dropdown", reason: "dropdown = INC 3; title disagrees" }],
    };
    const [included, review] = buildSheets(d, fields, { exportedAt: new Date("2026-03-02T00:00:00Z") });
    expect(included.rows[0].status).toBe("Open (Rev. 1)");
    expect(review.rows[0].status).toBe("Answered");
    expect(review.rows[0].reason).toBe("Increment field: INC 3; Title disagrees");
    expect(d.items[0].status).toBe("openRev1"); // source rows untouched
  });

  it("Highlights column: names in def order, top rule fill, no rule keys", () => {
    const d = {
      ...base,
      flagDefs: [
        { key: "hr_aaaaaa", label: "A", color: "red", active: true },
        { key: "impacting_field", label: "B", color: "blue", active: true },
        { key: "hr_off000", label: "Off", color: "green", active: false },
      ],
      items: [
        { ...base.items[0], flags: ["impacting_field", "hr_aaaaaa", "hr_off000"] },
        { id: "9", flags: [] },
      ],
      review: [{ id: "2", title: "U", customIdentifier: "R2", reason: "x", flags: ["impacting_field"] }],
    };
    const s = buildSheets(d, fields, { view: "INC 3" });
    expect(s[0].columns.map((c) => c.header)).toEqual(["RFI#", "Title", "Highlights", "New/Updated"]);
    expect(s[0].columns[2].fillKey).toBe("__flagFill");
    expect(s[0].rows.map((r) => r.__flags)).toEqual(["A, B", ""]);
    expect(s[0].rows.map((r) => r.__flagFill)).toEqual(["FFFFE2E2", null]);
    expect(s[1].columns.map((c) => c.header)).toContain("Highlights");
    expect(s[1].rows[0].__flags).toBe("B");
    expect(s[1].rows[0].__flagFill).toBe("FFDBEAFE");
    const text = JSON.stringify(s.flatMap((sh) => sh.rows.map((r) => r.__flags)));
    expect(text).not.toMatch(/hr_|impacting_field/);
  });
});

describe("buildSheets with unnamed ACC fields", () => {
  const UNNAMED = "aaaaaaaa-0000-4000-8000-000000000003";
  const DATE = "aaaaaaaa-0000-4000-8000-000000000004";
  const catalog = normalizeCatalog({
    projectId: "p1",
    itemKind: "rfi",
    version: 4,
    unnamedFields: 2,
    fields: [
      { key: "customIdentifier", origin: "builtin", name: "RFI #", type: "string", category: "core", hidden: false },
      { key: UNNAMED, origin: "custom", name: null, label: "Unnamed field 1", unnamed: true, type: "string", category: "customAttributes", hidden: false },
      { key: DATE, origin: "custom", name: null, label: "Unnamed field 2", unnamed: true, type: "date", category: "customAttributes", hidden: false },
    ],
  });
  const saved = [
    { key: "customIdentifier", label: "RFI#", enabled: true, order: 1 },
    { key: UNNAMED, label: UNNAMED, enabled: true, order: 2 },
    { key: DATE, enabled: true, order: 3 },
  ];

  it("exports unnamed columns under their neutral labels, dates typed as dates, never an id", () => {
    const rows = [{ id: "r1", customIdentifier: "05900", [UNNAMED]: "Unnamed option 2", [DATE]: "2026-10-30" }];
    const [included] = buildSheets({ items: rows }, resolveColumns(saved, catalog), { view: "INC 3" });
    const cols = included.columns.filter((c) => c.key === UNNAMED || c.key === DATE);
    expect(cols).toEqual([
      { key: UNNAMED, header: "Unnamed field 1", type: "string" },
      { key: DATE, header: "Unnamed field 2", type: "date" },
    ]);
    for (const c of included.columns) expect(c.header).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/i);
  });

  it("a column without any usable label is headed neutrally, not by its id", () => {
    const [included] = buildSheets({ items: [] }, [{ key: UNNAMED, enabled: true, order: 1 }], { view: "INC 3" });
    expect(included.columns.find((c) => c.key === UNNAMED).header).toBe("Unnamed field");
  });
});

describe("export follows the shown group", () => {
  it("About names the group as 'Show: <label>' right after the view; no group (legacy) adds nothing", () => {
    const about = buildSheets(base, fields, { view: "INC 3", group: "closed" }).at(-1);
    expect(about.rows[1]).toEqual({ item: "Show", value: "Closed" });
    expect(about.rows.map((r) => `${r.item}: ${r.value}`)).toContain("Show: Closed");
    const legacy = buildSheets(base, fields, { view: "INC 3" }).at(-1).rows;
    expect(legacy.find((r) => r.item === "Show")).toBeUndefined();
  });

  it("the default group is named too", () => {
    const about = buildSheets(base, fields, { view: "INC 3", group: "with_nya" }).at(-1).rows;
    expect(about.find((r) => r.item === "Show").value).toBe("With NYA now");
  });

  it("file names carry the group slug; without a group (legacy) they stay as before", () => {
    expect(exportFileName("RFI_Export", "INC 3", "open_other", "2026-12-03_10-00")).toBe(
      "RFI_Export_INC_3_Open_with_others_2026-12-03_10-00.xlsx"
    );
    expect(exportFileName("INC3_Log", "INC 3", "all", "S")).toBe("INC3_Log_INC_3_All_S.xlsx");
    expect(exportFileName("INC3_Log", "INC 3", "with_nya", "S")).toBe("INC3_Log_INC_3_With_NYA_now_S.xlsx");
    expect(exportFileName("RFI_Export", "INC 3", null, "S")).toBe("RFI_Export_INC_3_S.xlsx");
    expect(exportFileName("RFI_Export", "", undefined, "S")).toBe("RFI_Export_view_S.xlsx");
  });
});

describe("NYA columns in the export sheets", () => {
  it("sheet columns carry the NYA column definition", () => {
    const status = { id: "s", key: "nya:s", name: "NYA status", type: "choice", options: [] };
    const fields = [{ key: "nya:s", label: "NYA status", type: "nya-choice", enabled: true, order: 1, internal: status }];
    const [included] = buildSheets({ items: [] }, fields, { view: "INC 3" });
    expect(included.columns[0]).toMatchObject({ key: "nya:s", header: "NYA status", type: "nya-choice", internal: status });
  });
});

describe("highlight-filtered export", () => {
  const data = {
    items: [{ id: "a", flags: ["late"], newState: "new" }, { id: "b", flags: ["ccd"] }, { id: "c" }],
    review: [{ id: "d", flags: ["late"], newState: "updated" }, { id: "e" }],
    counts: { items: 3, review: 2, new: 5, updated: 7 },
    flagDefs: [{ key: "late", label: "Late", color: "orange", active: true }, { key: "ccd", label: "CCD", color: "teal", active: true }],
  };

  it("keeps only included rows with a chosen highlight; Needs review stays whole; counts match", () => {
    const out = highlightedOnly(data, ["late"]);
    expect(out.items.map((r) => r.id)).toEqual(["a"]);
    expect(out.review.map((r) => r.id)).toEqual(["d", "e"]);
    expect(out.counts).toEqual({ items: 1, review: 2, new: 1, updated: 1 });
    expect(highlightedOnly(data, ["late", "ccd"]).items.map((r) => r.id)).toEqual(["a", "b"]);
  });

  it("no chosen highlight: the whole group, unchanged", () => {
    expect(highlightedOnly(data, [])).toBe(data);
    expect(highlightedOnly(data, null)).toBe(data);
  });

  it("About says the rows are filtered and by which highlights", () => {
    const about = buildSheets(highlightedOnly(data, ["late"]), [], { view: "INC 3", highlights: ["Late"] }).at(-1).rows;
    expect(about.find((r) => r.item === "Filtered").value).toBe(highlightedNote(["Late"]));
    expect(highlightedNote(["Late", "CCD"])).toBe("Included: only rows highlighted Late, CCD. Needs review: every row.");
    expect(about.find((r) => r.item === "Needs review").value).toBe("2");
    expect(about.find((r) => r.item === "Included").value).toBe("1");
    const plain = buildSheets(data, [], { view: "INC 3" }).at(-1).rows;
    expect(plain.find((r) => r.item === "Filtered")).toBeUndefined();
  });

  it("the file name says Highlighted", () => {
    expect(exportFileName("RFI_Export", "INC 3", "all", "S", { highlighted: true })).toBe("RFI_Export_INC_3_All_Highlighted_S.xlsx");
    expect(exportFileName("RFI_Export", "INC 3", "all", "S", { highlighted: false })).toBe("RFI_Export_INC_3_All_S.xlsx");
  });
});
