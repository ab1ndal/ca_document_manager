import { describe, it, expect } from "vitest";
import {
  REQUIRED_COLUMN_KEYS, CATEGORY_LABELS, audienceOf, scopeText, panelSubtitle, saveScopeText, savedToastText,
  lockedKeys, columnRows, availableByCategory, columnsDirty, GONE_HINT,
} from "../columnsPanel.js";

const col = (key, extra = {}) => ({ key, label: key.toUpperCase(), enabled: true, order: 1, type: "string", ...extra });
const UUID = "0b5a2c1e-1111-2222-3333-444455556666";
const UUID2 = "9b5a2c1e-1111-2222-3333-444455556666";
const catalog = (fields) => ({ catalog: { projectId: "p", version: 1, fields } });

describe("scope words", () => {
  it("names who sees it", () => {
    expect(audienceOf("shared")).toBe("everyone on the project");
    expect(audienceOf("private")).toBe("only you");
    expect(audienceOf(undefined)).toBe("only you");
  });
  it("legacy increments are always for everyone", () => {
    expect(scopeText({ name: "INC 3", visibility: "shared" })).toBe("INC 3 · everyone on the project");
    expect(panelSubtitle({ name: "INC 3", visibility: "shared" })).toBe("INC 3 · everyone on the project sees these columns");
  });
  it("a private view is for its owner only", () => {
    expect(scopeText({ name: "My review", visibility: "private" })).toBe("My review · only you");
    expect(panelSubtitle({ name: "My review", visibility: "private" })).toBe("My review · only you see these columns");
  });
  it("save bar and toast repeat the scope", () => {
    const s = { name: "INC 3", visibility: "shared" };
    expect(saveScopeText(s)).toBe("Saves for INC 3 · everyone on the project");
    expect(savedToastText(s)).toBe("Columns saved for INC 3 · everyone on the project");
  });
});

describe("rows", () => {
  it("locks required columns only when they are shown in the saved copy", () => {
    const saved = [col("customIdentifier"), col("title", { enabled: false }), col("status")];
    expect([...lockedKeys(saved)]).toEqual(["customIdentifier"]);
    expect(REQUIRED_COLUMN_KEYS.has("dueDate")).toBe(true);
  });

  it("lists shown columns in order and puts setup-hidden ones at the end, greyed", () => {
    const source = catalog([
      { key: "title", name: "Title", origin: "builtin" },
      { key: UUID, name: "Discipline", origin: "custom", hidden: true },
      { key: UUID2, name: null, label: "Unnamed field 2", origin: "custom", unnamed: true },
      { key: "status", name: "Status", origin: "builtin" },
    ]);
    const cols = [col("title"), col(UUID), col(UUID2, { label: "" }), col("status", { enabled: false })];
    const { listed, hidden } = columnRows(cols, source, new Set(["title"]));
    expect(listed.map((r) => [r.key, r.enabled, r.locked])).toEqual([
      ["title", true, true],
      [UUID2, true, false],
      ["status", false, false],
    ]);
    expect(listed[1]).toMatchObject({ label: "Unnamed field 2", unnamed: true });
    expect(hidden).toEqual([{ key: UUID, label: "Discipline" }]);
  });

  it("has no hidden group without a catalog", () => {
    const { listed, hidden, gone } = columnRows([col("title")], null, new Set());
    expect(listed).toHaveLength(1);
    expect(hidden).toEqual([]);
    expect(gone).toEqual([]);
  });

  it("lists saved columns the catalog no longer has, by their saved label, never an id", () => {
    const source = catalog([{ key: "title", name: "Title", origin: "builtin" }]);
    const cols = [col("title"), col(UUID, { label: "Old discipline" }), col(UUID2, { label: "" }), col("legacyKey", { label: UUID })];
    const { listed, hidden, gone } = columnRows(cols, source, new Set());
    expect(listed.map((r) => r.key)).toEqual(["title"]);
    expect(hidden).toEqual([]);
    expect(gone).toEqual([
      { key: UUID, label: "Old discipline" },
      { key: UUID2, label: "Unnamed field" },
      { key: "legacyKey", label: "Unnamed field" },
    ]);
    expect(GONE_HINT).toBe("No longer in ACC's field list");
  });

  it("offers fields not yet listed, by category, in sentence case", () => {
    const source = catalog([
      { key: "title", name: "Title", category: "core" },
      { key: "dueDate", name: "Due", category: "dates" },
      { key: UUID, name: "Discipline", category: "customAttributes" },
      { key: UUID2, name: "Gone", category: "customAttributes", hidden: true },
    ]);
    const groups = availableByCategory([col("title")], source);
    expect(groups.map((g) => [g.label, g.fields.map((f) => f.key)])).toEqual([
      ["Date fields", ["dueDate"]],
      ["Custom fields", [UUID]],
    ]);
    expect(CATEGORY_LABELS.core).toBe("Core fields");
  });

  it("dirty compares the column list", () => {
    expect(columnsDirty([col("a")], [col("a")])).toBe(false);
    expect(columnsDirty([col("a", { enabled: false })], [col("a")])).toBe(true);
  });
});

describe("NYA columns in the panel", () => {
  const hot = { id: "hot", key: "nya:hot", name: "Hot", type: "text", scope: "view", viewId: "v3", options: [] };
  const engr = { id: "engr", key: "nya:engr", name: "Engr", type: "text", scope: "project", viewId: null, options: [] };
  const base = [{ key: "title", name: "Title", origin: "builtin" }];
  const src = (internal) => ({ ...catalog(base), internal });
  const cols = [
    col("title"),
    col("nya:hot", { label: "Hot" }),
    col("nya:gone", { label: "Old notes" }),
    col("nya:x", { label: "" }),
  ];

  it("nya keys never appear in gone; each in exactly one of listed / archived / notLoaded", () => {
    const loaded = columnRows(cols, src([hot]), new Set(), { viewId: "v3" });
    expect(loaded.gone).toEqual([]);
    expect(loaded.listed.map((r) => r.key)).toEqual(["title", "nya:hot"]);
    expect(loaded.listed[1]).toMatchObject({ nya: true, label: "Hot" });
    expect(loaded.archived).toEqual([
      { key: "nya:gone", label: "Old notes", reason: "archived" },
      { key: "nya:x", label: "NYA column", reason: "archived" },
    ]);
    expect(loaded.notLoaded).toEqual([]);

    const unknown = columnRows(cols, src(null), new Set(), { viewId: "v3" });
    expect(unknown.gone).toEqual([]);
    expect(unknown.listed.map((r) => r.key)).toEqual(["title"]);
    expect(unknown.archived).toEqual([]);
    expect(unknown.notLoaded.map((r) => [r.key, r.reason])).toEqual([
      ["nya:hot", "not_loaded"], ["nya:gone", "not_loaded"], ["nya:x", "not_loaded"],
    ]);
  });

  it("archived and foreign nya keys are kept on save (columns untouched)", () => {
    const before = JSON.stringify(cols);
    columnRows(cols, src([hot]), new Set(), { viewId: "v3" });
    expect(JSON.stringify(cols)).toBe(before);
  });

  it("offers this view's NYA columns not yet listed under NYA columns", () => {
    const groups = availableByCategory([col("title"), col("nya:hot")], src([hot, engr]), { viewId: "v3" });
    const nya = groups.find((g) => g.category === "nya");
    expect(nya.label).toBe("NYA columns");
    expect(nya.fields.map((f) => f.key)).toEqual(["nya:engr"]);
    expect(CATEGORY_LABELS.nya).toBe("NYA columns");
  });
});
