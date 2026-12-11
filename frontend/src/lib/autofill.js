// Auto-filled NYA columns (backend `autofill.py`, spec 2026-12-11-autofill-columns-design.md):
// rule words for the column dialog, the Files picker's list, and the "+N" suggestions a cell a
// person wrote carries (`row._suggest[key]`).

export const FILES_SHOWN = 3;
export const RULE_HELP =
  "Fills empty cells after each sync. Cells people edited are never changed; new finds show as suggestions.";
export const DETAIL_REFS_WORDS = "Detail references from the title, question and responses";
export const ATTACHMENTS_WORDS = "ACC attachments whose name contains";
export const CONTAINS_MAX = 40;

/** The rules a column of `type` (project scope, RFIs) can carry: [{rule, words}]. */
export function rulesFor(column) {
  if (!column || column.scope !== "project" || (column.itemKind && column.itemKind !== "rfi")) return [];
  if (column.type === "text") return [{ rule: "detail_refs", words: DETAIL_REFS_WORDS }];
  if (column.type === "files") return [{ rule: "attachments", words: ATTACHMENTS_WORDS }];
  return [];
}

/** The rule the dialog saves: null (off), or the server's shape; `contains` trimmed. */
export function ruleBody(rule, contains = "") {
  if (rule === "detail_refs") return { rule };
  if (rule === "attachments") return { rule, contains: String(contains || "").trim() };
  return null;
}

/** Whether a rule can be saved (attachments needs 1-40 characters). */
export function ruleValid(body) {
  if (!body) return true;
  if (body.rule === "attachments") return body.contains.length >= 1 && body.contains.length <= CONTAINS_MAX;
  return body.rule === "detail_refs";
}

/** The checklist: the RFI's files (listed now) then the cell's other files ("no longer in ACC"
 * once the listing was read). [{src, ref, name, checked, gone}] */
export function filesChecklist(listing, chosen, loaded = true) {
  const picked = new Set((chosen || []).map((f) => f.ref));
  const listed = (listing || []).filter((f) => f && f.ref);
  const refs = new Set(listed.map((f) => f.ref));
  return [
    ...listed.map((f) => ({ src: "acc", ref: f.ref, name: f.name, checked: picked.has(f.ref), gone: false })),
    ...(chosen || []).filter((f) => !refs.has(f.ref)).map((f) => ({ ...f, checked: true, gone: loaded })),
  ];
}

/** `chosen` with `file` added at the end, or removed when it is there. */
export function toggleFile(chosen, file) {
  const list = chosen || [];
  if (list.some((f) => f.ref === file.ref)) return list.filter((f) => f.ref !== file.ref);
  return [...list, { src: "acc", ref: file.ref, name: file.name }];
}

/** The suggestions of one cell (`row._suggest[key]`), [] when none. */
export const suggestionsOf = (row, key) => (Array.isArray(row?._suggest?.[key]) ? row._suggest[key] : []);

/** What the dismiss route takes for a suggestion: a reference as found, a file by its ref. */
export const dismissValue = (s) => (s && typeof s === "object" ? s.ref : s);

/** The cell value with `items` (suggestions) added: Text "a; b", Files appended. */
export function withSuggestions(column, value, items) {
  if (column?.type === "files") {
    let out = Array.isArray(value) ? value : [];
    for (const f of items) if (!out.some((x) => x.ref === f.ref)) out = [...out, f];
    return out;
  }
  const parts = [value ? String(value).trim() : "", ...items].filter(Boolean);
  return parts.join("; ");
}
