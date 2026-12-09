import { describe, it, expect, vi } from "vitest";
import { ApiError, ConflictError, ForbiddenError, NotFoundError } from "../api.js";
import {
  IMPORT_INSTRUCTIONS,
  SUBMITTAL_IMPORT_INSTRUCTIONS,
  STALE_CATALOG,
  emptyCustomText,
  importInstructions,
  builtinRows,
  builtinSummary,
  checkImportFile,
  customRows,
  errorText,
  fieldPath,
  fieldsHeader,
  importPreview,
  isFieldsUnavailable,
  itemLabel,
  savedText,
  patchCatalog,
  samplesText,
  usageText,
  validateName,
  splitCustomRows,
  missingFacts,
  missingNamesIntro,
  kindText,
  FIELDS_DESCRIPTION,
  MISSING_NAMES_TITLE,
} from "../fieldsSetup.js";

const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const INC = "ba7a05f1-1111-4222-8333-444455556666";
const CCD = "0c0c0c0c-aaaa-4bbb-8ccc-dddddddddddd";
const LOC = "77777777-aaaa-4bbb-8ccc-eeeeeeeeeeee";
const DEAD = "99999999-aaaa-4bbb-8ccc-ffffffffffff";
const OPT1 = "75373abc-1111-4222-8333-000000000001";
const OPT2 = "75373abc-1111-4222-8333-000000000002";
const OPT3 = "75373abc-1111-4222-8333-000000000003";

const catalog = {
  projectId: "ucsf-hdh",
  itemKind: "rfi",
  version: 42,
  fields: [
    { key: "status", origin: "builtin", name: "Status", nameSource: "builtin", type: "string", hidden: false },
    { key: "dueDate", origin: "builtin", name: "Due date", nameSource: "builtin", type: "date", hidden: true },
    {
      key: INC,
      origin: "custom",
      name: "Increment",
      nameSource: "manual",
      valueKind: "options",
      hidden: false,
      usage: { rfis: 34, examples: ["05887", "05891"], samples: [] },
      options: [
        { id: OPT1, name: "INC 1", nameSource: "import", hidden: false, usage: { rfis: 12, examples: ["05887"] } },
        { id: OPT2, name: null, nameSource: null, hidden: false, usage: { rfis: 1, examples: ["05900"] } },
        { id: OPT3, name: "INC 3", nameSource: "sync", hidden: true, usage: { rfis: 0, examples: [] } },
      ],
    },
    {
      key: CCD,
      origin: "custom",
      name: "CCD number",
      nameSource: "import",
      valueKind: "text",
      hidden: true,
      usage: { rfis: 2, examples: ["05001", INC], samples: ["CCD 12", OPT1, "CCD 14"] },
      options: [],
    },
    {
      key: LOC,
      origin: "custom",
      name: null,
      nameSource: null,
      valueKind: "options",
      hidden: false,
      usage: { rfis: 5, examples: ["05123"] },
      options: [{ id: OPT1, name: null, hidden: false, usage: { rfis: 5, examples: ["05123"] } }],
    },
    { key: DEAD, origin: "custom", name: null, nameSource: null, valueKind: "unknown", hidden: false, usage: { rfis: 0 } },
  ],
};

/** Every string reachable from `value`, skipping the `key` / `id` references (never rendered). */
function strings(value, out = []) {
  if (typeof value === "string") out.push(value);
  else if (Array.isArray(value)) value.forEach((v) => strings(v, out));
  else if (value && typeof value === "object") {
    for (const [k, v] of Object.entries(value)) if (k !== "key" && k !== "id") strings(v, out);
  }
  return out;
}

describe("fieldsHeader", () => {
  it("counts custom fields and those used on RFIs without a name", () => {
    expect(fieldsHeader(catalog)).toBe("4 fields · 1 needs a name");
  });

  it("uses the plural copy and handles an empty catalog", () => {
    const two = { ...catalog, fields: [...catalog.fields, { key: "x", origin: "custom", name: null, usage: { rfis: 3 } }] };
    expect(fieldsHeader(two)).toBe("5 fields · 2 need names");
    expect(fieldsHeader(null)).toBe("0 fields · 0 need names");
  });
});

describe("customRows", () => {
  const rows = customRows(catalog);

  it("lists unnamed fields first, then the catalog order", () => {
    expect(rows.map((r) => r.key)).toEqual([LOC, DEAD, INC, CCD]);
    expect(rows.map((r) => r.title)).toEqual(["Unnamed field", "Unnamed field", "Increment", "CCD number"]);
  });

  it("flags only unnamed fields that are used on RFIs", () => {
    expect(rows.map((r) => r.needsName)).toEqual([true, false, false, false]);
    expect(rows[0].name).toBe("");
  });

  it("says where a name came from", () => {
    expect(rows.find((r) => r.key === INC).source).toBe("Named by hand");
    expect(rows.find((r) => r.key === CCD).source).toBe("From ACC export");
    expect(rows.find((r) => r.key === LOC).source).toBe("");
    const opts = rows.find((r) => r.key === INC).options;
    expect(opts.find((o) => o.id === OPT1).source).toBe("From ACC export");
    expect(opts.find((o) => o.id === OPT3).source).toBe("From ACC");
  });

  it("describes usage with RFI numbers, omitting it when unused", () => {
    expect(rows.find((r) => r.key === INC).usage).toBe("Used on 34 RFIs, e.g. 05887, 05891");
    expect(rows.find((r) => r.key === CCD).usage).toBe("Used on 2 RFIs, e.g. 05001");
    expect(rows.find((r) => r.key === DEAD).usage).toBe("");
    expect(usageText({ rfis: 1, examples: [] })).toBe("Used on 1 RFI");
  });

  it("shows sample text values, never ids", () => {
    expect(rows.find((r) => r.key === CCD).samples).toBe("Values like “CCD 12”, “CCD 14”");
    expect(samplesText(undefined)).toBe("");
  });

  it("lists options unnamed first with the same shape", () => {
    const inc = rows.find((r) => r.key === INC);
    expect(inc.options.map((o) => o.title)).toEqual(["Unnamed option", "INC 1", "INC 3"]);
    expect(inc.options[0]).toMatchObject({ unnamed: true, needsName: true, usage: "Used on 1 RFI, e.g. 05900" });
    expect(inc.options[2].hidden).toBe(true);
    expect(inc.optionsSummary).toBe("3 options · 1 needs a name");
  });

  it("keeps hidden flags", () => {
    expect(rows.find((r) => r.key === CCD).hidden).toBe(true);
  });
});

describe("builtinRows", () => {
  it("lists built-ins with their hidden flag", () => {
    expect(builtinRows(catalog)).toEqual([
      { key: "status", title: "Status", hidden: false },
      { key: "dueDate", title: "Due date", hidden: true },
    ]);
    expect(builtinSummary(catalog)).toBe("2 built-in fields · 1 hidden");
  });
});

describe("importPreview", () => {
  const summary = {
    dryRun: true,
    rows: 124,
    joined: 120,
    fieldsNamed: 3,
    optionsNamed: 14,
    kept: [{ header: "Increment #", name: "Increment" }],
    conflicts: [`Column "Area" could be two fields (${LOC})`],
    columns: [{ header: "Increment #", field: "Increment" }],
  };

  it("summarises a dry run in words", () => {
    const p = importPreview(summary);
    expect(p.line).toBe("This export names 3 fields and 14 options; 1 conflict.");
    expect(p.detail).toBe("Matched 120 of 124 RFIs in the export to this project.");
    expect(p.kept).toEqual(['Kept your name "Increment" for column "Increment #"']);
    expect(p.conflicts).toHaveLength(1);
  });

  it("summarises an applied import and pluralises", () => {
    expect(importPreview({ ...summary, dryRun: false, fieldsNamed: 1, optionsNamed: 1 }).line).toBe("Named 1 field and 1 option.");
    expect(importPreview({ dryRun: true, conflicts: [] }).line).toBe("This export names 0 fields and 0 options; no conflicts.");
  });

  it("test_no_uuid_in_any_view_model_string", () => {
    const all = [
      fieldsHeader(catalog),
      customRows(catalog),
      builtinRows(catalog),
      builtinSummary(catalog),
      importPreview(summary),
      IMPORT_INSTRUCTIONS,
    ];
    for (const r of customRows(catalog)) {
      all.push(itemLabel(r), savedText({ hidden: true }, r.title), savedText({ name: null }, r.title));
      for (const o of r.options) all.push(itemLabel(o, r));
    }
    const texts = strings(all);
    expect(texts.length).toBeGreaterThan(20);
    for (const t of texts) expect(t).not.toMatch(UUID_RE);
  });

  it("never shows a name that is itself an id", () => {
    const leaked = { ...catalog, fields: [{ key: INC, origin: "custom", name: OPT1, nameSource: "sync", usage: { rfis: 1 } }] };
    const [row] = customRows(leaked);
    expect(row.title).toBe("Unnamed field");
    expect(strings(row).join(" ")).not.toMatch(UUID_RE);
  });
});

describe("itemLabel / savedText", () => {
  it("names rows for screen readers without ids", () => {
    const [loc, , inc] = customRows(catalog);
    expect(itemLabel(loc)).toBe("Unnamed field (Used on 5 RFIs, e.g. 05123)");
    expect(itemLabel(inc)).toBe("Increment");
    expect(itemLabel(inc.options[1], inc)).toBe("INC 1 in Increment");
  });

  it("words saved changes", () => {
    expect(savedText({ name: "Area" }, "Unnamed field")).toBe("Saved the name “Area”.");
    expect(savedText({ name: null }, "Area")).toBe("Cleared the name you gave “Area”.");
    expect(savedText({ hidden: true }, "Area")).toBe("“Area” is hidden from tables, the RFI panel and exports.");
    expect(savedText({ hidden: false }, "Area")).toBe("“Area” shows in tables, the RFI panel and exports again.");
  });
});

describe("validateName / checkImportFile", () => {
  it("allows clearing and refuses long or control-character names", () => {
    expect(validateName("")).toBeNull();
    expect(validateName("  Increment ")).toBeNull();
    expect(validateName("a".repeat(121))).toEqual(expect.any(String));
    expect(validateName("a\tb")).toEqual(expect.any(String));
  });

  it("accepts Excel and CSV under 10 MB", () => {
    expect(checkImportFile({ name: "RFIs.XLSX", size: 1000 })).toBeNull();
    expect(checkImportFile({ name: "rfis.csv", size: 1000 })).toBeNull();
    expect(checkImportFile({ name: "rfis.pdf", size: 1000 })).toMatch(/Excel/);
    expect(checkImportFile({ name: "rfis.xlsx", size: 11 * 1024 * 1024 })).toMatch(/10 MB/);
    expect(checkImportFile(null)).toEqual(expect.any(String));
  });
});

describe("errorText", () => {
  it("words both 409s", () => {
    expect(errorText(new ConflictError(null, { error: "duplicate_name", what: "field", name: "Increment" }))).toBe(
      'Another field is already called "Increment"'
    );
    expect(errorText(new ConflictError(null, { error: "duplicate_name", what: "option", name: "INC 1" }))).toBe(
      'Another option is already called "INC 1"'
    );
    expect(errorText(new ConflictError(null, { error: "stale_catalog", catalog: {} }))).toBe(STALE_CATALOG);
  });

  it("words upload and name errors, else falls back to setup wording", () => {
    expect(errorText(new ApiError(413, { error: "file_too_large", maxMb: 10 }))).toBe("That file is larger than 10 MB.");
    expect(errorText(new ApiError(413, { error: "export_too_large", maxRows: 50000 }))).toBe(
      "That export has too many rows to read (at most 50,000). Export only the RFI log from ACC.");
    expect(errorText(new ApiError(413, { error: "export_too_large" }))).toMatch(/^That export has too many rows to read. /);
    expect(errorText(new ApiError(400, { error: "unreadable_file" }))).toMatch(/Couldn't read that file/);
    expect(errorText(new ApiError(400, { error: "invalid_name" }))).toMatch(/120 characters/);
    expect(errorText(new ForbiddenError({}))).toBe("You don't have permission to do that.");
    expect(errorText(new ApiError(0, null))).toBe("Can't reach the server.");
  });

  it("never shows an id from a duplicate name", () => {
    expect(errorText(new ConflictError(null, { error: "duplicate_name", what: "field", name: INC }))).not.toMatch(UUID_RE);
  });
});

describe("isFieldsUnavailable", () => {
  it("is a 404 without an error code (route not deployed)", () => {
    expect(isFieldsUnavailable(new NotFoundError({ detail: "Not Found" }))).toBe(true);
    expect(isFieldsUnavailable(new NotFoundError({ error: "not_found" }))).toBe(false);
    expect(isFieldsUnavailable(new ForbiddenError({}))).toBe(false);
  });
});

describe("patchCatalog", () => {
  const fresh = { ...catalog, version: 43 };
  const saved = { ...catalog, version: 44 };

  it("sends the held version and returns the new catalog", async () => {
    const api = { patch: vi.fn().mockResolvedValue(saved) };
    const res = await patchCatalog(api, fieldPath(INC), { name: "Inc" }, 42);
    expect(api.patch).toHaveBeenCalledWith(`/fields/${INC}`, { name: "Inc", version: 42 }, { timeoutMs: undefined });
    expect(res).toMatchObject({ retried: false, catalog: { version: 44 } });
  });

  it("adopts the fresh catalog on stale_catalog and retries the same edit once", async () => {
    const onStale = vi.fn();
    const api = {
      patch: vi
        .fn()
        .mockRejectedValueOnce(new ConflictError(null, { error: "stale_catalog", catalog: fresh }))
        .mockResolvedValueOnce(saved),
    };
    const res = await patchCatalog(api, fieldPath(INC, OPT1), { hidden: true }, 42, { onStale });
    expect(api.patch).toHaveBeenCalledTimes(2);
    expect(api.patch.mock.calls[1][0]).toBe(`/fields/${INC}/options/${OPT1}`);
    expect(api.patch.mock.calls[1][1]).toEqual({ hidden: true, version: 43 });
    expect(onStale).toHaveBeenCalledWith(expect.objectContaining({ version: 43 }));
    expect(res.retried).toBe(true);
  });

  it("retries only once and passes other errors through", async () => {
    const stale = new ConflictError(null, { error: "stale_catalog", catalog: fresh });
    const api = { patch: vi.fn().mockRejectedValue(stale) };
    await expect(patchCatalog(api, "/fields/x", { name: "A" }, 1)).rejects.toBe(stale);
    expect(api.patch).toHaveBeenCalledTimes(2);

    const dup = new ConflictError(null, { error: "duplicate_name", what: "field", name: "A" });
    const api2 = { patch: vi.fn().mockRejectedValue(dup) };
    await expect(patchCatalog(api2, "/fields/x", { name: "A" }, 1)).rejects.toBe(dup);
    expect(api2.patch).toHaveBeenCalledTimes(1);
  });
});

describe("fields missing names", () => {
  // the server's neutral labels (numbered by place among all custom fields)
  const labelled = {
    ...catalog,
    fields: catalog.fields.map((f) =>
      f.key === LOC
        ? { ...f, label: "Unnamed field 1", unnamed: true, options: [{ ...f.options[0], label: "Unnamed option 1", unnamed: true }] }
        : f.key === DEAD
          ? { ...f, label: "Unnamed field 2", unnamed: true }
          : f
    ),
  };

  it("lists unnamed fields that hold values, with label, type, count and examples", () => {
    const { missing, rest } = splitCustomRows(labelled);
    expect(missing.map((r) => r.title)).toEqual(["Unnamed field 1"]);
    expect(missingFacts(missing[0])).toBe("Dropdown · Used on 5 RFIs, e.g. 05123");
    expect(missing[0].options[0].title).toBe("Unnamed option 1");
    // unused unnamed fields and named fields stay in the main list; nothing is dropped
    expect(rest.map((r) => r.title)).toEqual(["Unnamed field 2", "Increment", "CCD number"]);
    expect(missing.length + rest.length).toBe(4);
  });

  it("a hidden unnamed field is the admin's choice, not missing", () => {
    const hidden = { ...labelled, fields: labelled.fields.map((f) => (f.key === LOC ? { ...f, hidden: true } : f)) };
    expect(splitCustomRows(hidden).missing).toEqual([]);
  });

  it("words the list and value types", () => {
    expect(MISSING_NAMES_TITLE).toBe("Fields missing names");
    expect(missingNamesIntro(0)).toBe("");
    expect(missingNamesIntro(1)).toMatch(/^This ACC field holds values on RFIs but has no name\./);
    expect(missingNamesIntro(8)).toMatch(/^These 8 ACC fields hold values/);
    expect(kindText("date")).toBe("Date");
    expect(kindText("number")).toBe("Number");
    expect(kindText(undefined)).toBe("Unknown type");
    expect(FIELDS_DESCRIPTION).toMatch(/every table, the RFI panel and exports for this project/);
    expect(FIELDS_DESCRIPTION).toMatch(/Switch a field off/);
  });

  it("no missing-names string is an id", () => {
    const { missing, rest } = splitCustomRows(labelled);
    const all = [...missing, ...rest].flatMap((r) => [r.title, missingFacts(r), itemLabel(r), ...r.options.map((o) => itemLabel(o, r))]);
    for (const text of all) expect(text).not.toMatch(UUID_RE);
  });
});

describe("submittal export import words", () => {
  const summary = {
    kind: "submittal",
    dryRun: true,
    rows: 8,
    joined: 7,
    changed: 2,
    companiesNamed: 2,
    rolesNamed: 1,
    peopleNamed: 5,
    peopleCompanies: 2,
    conflicts: ['The export calls a company "Known Company Inc"; this project knows it as "Known Co" (kept)'],
    fieldChecks: [
      { header: "PHASE", field: "PHASE", status: "match" },
      { header: "Review Kind", field: "Review Type", status: "by_values" },
      { header: "Created By", field: "Created By", status: "few_values" },
    ],
    fieldNotes: [`Column "Extra Notes" matches no ACC field (${LOC})`],
    fieldsNamed: 0,
    optionsNamed: 0,
    columns: [],
    kept: [],
  };

  it("names companies, roles and people, and says what changed", () => {
    const p = importPreview(summary);
    expect(p.line).toBe("This export names 2 companies, 1 role and 5 people; 1 conflict.");
    expect(p.detail).toBe(
      "Matched 7 of 8 submittals in the export to this project. 2 submittals changed in ACC since the export: only their creators were read. Adds the company of 2 people.",
    );
    expect(p.fieldsLine).toBe("Custom fields: 1 of 3 columns match the fields ACC sends by name.");
    expect(p.fieldNotes).toEqual([
      "“Review Kind”: matched by its values",
      "“Created By”: too few values to check",
      'Column "Extra Notes" matches no ACC field (an unnamed item)',
    ]);
    expect(p.keepNote).toMatch(/already has are never replaced/);
    expect(p.kept).toEqual([]);
    for (const t of [p.line, p.detail, p.fieldsLine, ...p.fieldNotes, ...p.conflicts]) expect(t).not.toMatch(UUID_RE);
  });

  it("words an applied import and singulars", () => {
    const p = importPreview({ kind: "submittal", dryRun: false, rows: 1, joined: 1, changed: 1, companiesNamed: 1, rolesNamed: 0, peopleNamed: 1 });
    expect(p.line).toBe("Named 1 company, 0 roles and 1 person.");
    expect(p.detail).toBe("Matched 1 of 1 submittal in the export to this project. 1 submittal changed in ACC since the export: only its creator was read.");
    expect(p.fieldsLine).toBe("");
    expect(importPreview({ kind: "submittal", dryRun: true }).line).toBe("This export names 0 companies, 0 roles and 0 people; no conflicts.");
  });

  it("keeps the RFI words for an RFI summary", () => {
    const p = importPreview({ dryRun: true, fieldsNamed: 1, optionsNamed: 2, conflicts: [] });
    expect(p.line).toBe("This export names 1 field and 2 options; no conflicts.");
    expect(p.fieldNotes).toEqual([]);
    expect(p.keepNote).toBe("Names you gave by hand are never replaced.");
  });

  it("tells where each kind's export is and what an empty submittal list means", () => {
    expect(importInstructions()).toBe(IMPORT_INSTRUCTIONS);
    expect(importInstructions("rfi")).toBe(IMPORT_INSTRUCTIONS);
    expect(importInstructions("submittal")).toBe(SUBMITTAL_IMPORT_INSTRUCTIONS);
    expect(SUBMITTAL_IMPORT_INSTRUCTIONS).toMatch(/Submittals → Export/);
    expect(emptyCustomText("rfi")).toMatch(/^No custom fields yet/);
    expect(emptyCustomText("submittal")).toMatch(/ACC sends submittal custom fields with their names/);
  });

  it("words a running submittal sync", () => {
    expect(errorText(new ConflictError(null, { error: "sync_running" }))).toMatch(/submittal sync is running/);
  });
});
