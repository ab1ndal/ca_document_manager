// View-model for the setup page's "Fields" section (components/setup/FieldsSection.jsx).
// Input: the project's field catalog (GET /fields?kind=rfi&all=1, spec §Frontend JSON) and the
// import summary (POST /fields/import). Every string the section shows is produced here, so the
// tests can prove no attribute or option id ever reaches the page. `key` / `id` properties are
// references for requests and React keys only; they are never rendered.

import { NotFoundError } from "./api.js";
import { DEFAULT_KIND, kindParam, normalizeKind } from "./itemKinds.js";
import { UUID_SOURCE, fieldLabel, isOpaqueId, normalizeCatalog, optionLabel } from "./fieldCatalog.js";
import { describeSetupError } from "./setup.js";

export const UNNAMED_FIELD = "Unnamed field";
export const UNNAMED_OPTION = "Unnamed option";
export const NEEDS_NAME = "Needs a name";
export const IMPORT_INSTRUCTIONS = "In ACC: RFIs → Export → Excel, with all columns.";
export const SUBMITTAL_IMPORT_INSTRUCTIONS = "In ACC: Submittals → Export → Excel, with all columns.";

/** The Fields section's text when a kind has no custom fields to list (editors). */
export function emptyCustomText(kind = DEFAULT_KIND) {
  return normalizeKind(kind) === "submittal"
    ? "ACC sends submittal custom fields with their names. Import an ACC export to name companies and people and to check the custom columns."
    : "No custom fields yet. They appear here once a sync finds them on RFIs, or when you import an ACC export.";
}

/** Where to get the export of one document kind (the Fields section's hint). */
export function importInstructions(kind = DEFAULT_KIND) {
  return normalizeKind(kind) === "submittal" ? SUBMITTAL_IMPORT_INSTRUCTIONS : IMPORT_INSTRUCTIONS;
}
export const STALE_CATALOG =
  "Someone else changed the fields — your edit was re-applied to the latest list.";
export const NOT_AVAILABLE = "Naming and hiding fields isn't available on this server yet.";
export const MAX_NAME_LENGTH = 120;
export const MAX_IMPORT_MB = 10;
export const IMPORT_ACCEPT = ".xlsx,.xlsm,.csv";

const IMPORT_EXTENSIONS = [".xlsx", ".xlsm", ".csv"];
const SOURCE_WORDS = { import: "From ACC export", manual: "Named by hand", sync: "From ACC" };
// What kind of values a field holds (catalog valueKind), in words.
const KIND_WORDS = {
  options: "Dropdown",
  text: "Text",
  number: "Number",
  date: "Date",
  people: "People",
  location: "Location",
  complex: "List",
};
export const FIELDS_DESCRIPTION =
  "Name the custom fields ACC sends and choose which fields show. Switch a field off to leave it out of every table, the RFI panel and exports for this project. A field without a name still shows, as “Unnamed field 1” and so on, until you name it.";
export const MISSING_NAMES_TITLE = "Fields missing names";
// Any UUID inside a longer string (the catalog check, isOpaqueId, is whole-string only).
const HAS_UUID = new RegExp(UUID_SOURCE, "i");
const UUID_ANYWHERE = new RegExp(UUID_SOURCE, "gi");
const CONTROL = /\p{C}/u;

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const isText = (s) => typeof s === "string" && s.trim() !== "";
/** A name worth showing: present and not an id that leaked into a name column. */
const shownName = (name) => (isText(name) && !isOpaqueId(name.trim()) ? name.trim() : null);
const safeList = (xs) => (Array.isArray(xs) ? xs : []).filter((s) => isText(s) && !HAS_UUID.test(s));
const quoteList = (xs) => xs.map((s) => `“${s}”`).join(", ");

function scrubIds(s) {
  return String(s).replace(UUID_ANYWHERE, "an unnamed item");
}

const usageCount = (x) => {
  const n = x?.usage?.rfis;
  return typeof n === "number" && Number.isFinite(n) && n > 0 ? n : 0;
};

/** "Used on 34 RFIs, e.g. 05887, 05891"; "" when unused. RFI numbers only, never ids. */
export function usageText(usage) {
  const n = usageCount({ usage });
  if (!n) return "";
  const examples = safeList(usage.examples).slice(0, 2);
  const used = `Used on ${plural(n, "RFI")}`;
  return examples.length ? `${used}, e.g. ${examples.join(", ")}` : used;
}

/** Sample free-text values ("Values like “Level 2”, “Roof”"); "" when there are none. */
export function samplesText(usage) {
  const samples = safeList(usage?.samples).slice(0, 3);
  return samples.length ? `Values like ${quoteList(samples)}` : "";
}

export const sourceText = (nameSource) => SOURCE_WORDS[nameSource] ?? "";

/** The value type in words ("Dropdown", "Date", …); "Unknown type" when not known yet. */
export const kindText = (valueKind) => KIND_WORDS[valueKind] ?? "Unknown type";

const customFields = (catalog) => (catalog?.fields || []).filter((f) => f.origin === "custom");
const needsName = (x) => shownName(x.name) === null && usageCount(x) > 0;
const unnamedFirst = (rows) => [...rows.filter((r) => r.unnamed), ...rows.filter((r) => !r.unnamed)];

/** "12 fields · 2 need names": custom fields, and those with values on RFIs but no name. */
export function fieldsHeader(catalog) {
  const fields = customFields(catalog);
  const m = fields.filter(needsName).length;
  return `${plural(fields.length, "field")} · ${m === 1 ? "1 needs a name" : `${m} need names`}`;
}

function optionRow(o) {
  const name = shownName(o.name);
  return {
    id: o.id,
    name: name ?? "",
    title: name ?? optionLabel(o),
    unnamed: name === null,
    needsName: needsName(o),
    source: name === null ? "" : sourceText(o.nameSource),
    usage: usageText(o.usage),
    hidden: !!o.hidden,
  };
}

function optionsSummary(options) {
  if (!options.length) return "";
  const missing = options.filter((o) => o.needsName).length;
  const base = plural(options.length, "option");
  return missing ? `${base} · ${missing === 1 ? "1 needs a name" : `${missing} need names`}` : base;
}

/**
 * Custom fields for the editor, unnamed first (then catalog order):
 * [{key, name, title, unnamed, needsName, source, usage, samples, hidden, options, optionsSummary}].
 * `name` is the editable text ("" when unnamed); `title` what a reader sees.
 */
export function customRows(catalog) {
  const rows = customFields(catalog).map((f) => {
    const name = shownName(f.name);
    const options = unnamedFirst((Array.isArray(f.options) ? f.options : []).filter((o) => o && typeof o.id === "string").map(optionRow));
    return {
      key: f.key,
      name: name ?? "",
      title: name ?? fieldLabel(f),
      unnamed: name === null,
      needsName: needsName(f),
      kind: kindText(f.valueKind),
      source: name === null ? "" : sourceText(f.nameSource),
      usage: usageText(f.usage),
      samples: samplesText(f.usage),
      hidden: !!f.hidden,
      options,
      optionsSummary: optionsSummary(options),
    };
  });
  return unnamedFirst(rows);
}

/**
 * The custom rows split for the editor: `missing` = unnamed, not hidden and carrying values on
 * RFIs (the "Fields missing names" list at the top: neutral label, value type, RFI count and
 * example RFI numbers); `rest` = every other custom field (unnamed first, as `customRows`).
 */
export function splitCustomRows(catalog) {
  const rows = customRows(catalog);
  const isMissing = (r) => r.needsName && !r.hidden;
  return { missing: rows.filter(isMissing), rest: rows.filter((r) => !isMissing(r)) };
}

/** "Dropdown · Used on 133 RFIs, e.g. 05887, 05891": the facts line of a missing-name row. */
export function missingFacts(row) {
  return [row.kind, row.usage].filter(Boolean).join(" · ");
}

/** The line under "Fields missing names". */
export function missingNamesIntro(n) {
  if (!n) return "";
  return n === 1
    ? "This ACC field holds values on RFIs but has no name. It shows under the label below in tables, the RFI panel and exports until you name it."
    : `These ${n} ACC fields hold values on RFIs but have no name. They show under the labels below in tables, the RFI panel and exports until you name them.`;
}

/** Built-in fields: [{key, title, hidden}] in catalog order. */
export function builtinRows(catalog) {
  return (catalog?.fields || [])
    .filter((f) => f.origin === "builtin")
    .map((f) => ({ key: f.key, title: shownName(f.name) ?? UNNAMED_FIELD, hidden: !!f.hidden }));
}

/** Words for the hidden-count line of the built-in list ("Built-in fields · 2 hidden"). */
export function builtinSummary(catalog) {
  const rows = builtinRows(catalog);
  const hidden = rows.filter((r) => r.hidden).length;
  return hidden ? `${plural(rows.length, "built-in field")} · ${hidden} hidden` : plural(rows.length, "built-in field");
}

const count = (n) => (typeof n === "number" && Number.isFinite(n) && n > 0 ? n : 0);

// A custom column's check (submittal import `fieldChecks[].status`) in words; "match" says nothing.
const FIELD_CHECK_WORDS = {
  few_values: "too few values to check",
  by_values: "matched by its values",
  values_differ: "values differ from ACC",
};

/**
 * A Submittals log import summary in words (see importPreview). Nothing about fields is
 * written (ACC names submittal custom fields itself): the columns are only checked.
 */
function submittalImportPreview(s) {
  const c = count(s.companiesNamed);
  const r = count(s.rolesNamed);
  const p = count(s.peopleNamed);
  const conflicts = (Array.isArray(s.conflicts) ? s.conflicts : []).filter(isText).map(scrubIds);
  const what = `${plural(c, "company", "companies")}, ${plural(r, "role")} and ${plural(p, "person", "people")}`;
  const line =
    s.dryRun === false
      ? `Named ${what}.`
      : `This export names ${what}; ${conflicts.length ? plural(conflicts.length, "conflict") : "no conflicts"}.`;
  const rows = count(s.rows);
  const parts = [];
  if (rows) parts.push(`Matched ${count(s.joined)} of ${plural(rows, "submittal")} in the export to this project.`);
  const changed = count(s.changed);
  if (changed) {
    parts.push(`${plural(changed, "submittal")} changed in ACC since the export: only ${changed === 1 ? "its creator was" : "their creators were"} read.`);
  }
  const companies = count(s.peopleCompanies);
  if (companies) parts.push(`Adds the company of ${plural(companies, "person", "people")}.`);
  const checks = (Array.isArray(s.fieldChecks) ? s.fieldChecks : []).filter((f) => f && isText(f.header));
  const matched = checks.filter((f) => f.status === "match").length;
  const fieldsLine = checks.length
    ? `Custom fields: ${matched} of ${plural(checks.length, "column")} match the fields ACC sends by name.`
    : "";
  const fieldNotes = [
    ...checks
      .filter((f) => FIELD_CHECK_WORDS[f.status])
      .map((f) => `“${f.header}”: ${FIELD_CHECK_WORDS[f.status]}`),
    ...(Array.isArray(s.fieldNotes) ? s.fieldNotes : []).filter(isText),
  ].map(scrubIds);
  return {
    line,
    detail: parts.join(" "),
    kept: [],
    conflicts,
    fieldsLine,
    fieldNotes,
    keepNote: "Names this project already has are never replaced.",
  };
}

/**
 * The import summary (`summary["ui"]` from the server) in words:
 * {line, detail, kept: [string], conflicts: [string], fieldsLine, fieldNotes: [string], keepNote}.
 * RFI log: `line` = "This export names 3 fields and 14 options; 1 conflict." (dry run) or
 * "Named 3 fields and 14 options." (applied). Submittals log (`kind: "submittal"`):
 * "This export names 2 companies, 1 role and 5 people; no conflicts.", with the custom
 * columns' checks in `fieldsLine` / `fieldNotes`.
 */
export function importPreview(summary) {
  const s = summary && typeof summary === "object" ? summary : {};
  if (s.kind === "submittal") return submittalImportPreview(s);
  const f = count(s.fieldsNamed);
  const o = count(s.optionsNamed);
  const conflicts = (Array.isArray(s.conflicts) ? s.conflicts : []).filter(isText).map(scrubIds);
  const c = conflicts.length;
  const what = `${plural(f, "field")} and ${plural(o, "option")}`;
  const line =
    s.dryRun === false
      ? `Named ${what}.`
      : `This export names ${what}; ${c ? plural(c, "conflict") : "no conflicts"}.`;
  const rows = count(s.rows);
  const joined = count(s.joined);
  const detail = rows ? `Matched ${joined} of ${plural(rows, "RFI")} in the export to this project.` : "";
  const kept = (Array.isArray(s.kept) ? s.kept : [])
    .filter((k) => k && isText(k.name) && isText(k.header))
    .map((k) => scrubIds(`Kept your name "${k.name}" for column "${k.header}"`));
  return { line, detail, kept, conflicts, fieldsLine: "", fieldNotes: [], keepNote: "Names you gave by hand are never replaced." };
}

/** null when `name` can be saved ("" clears the hand-given name), else what to fix. */
export function validateName(name) {
  const v = String(name ?? "").trim();
  if (v.length > MAX_NAME_LENGTH) return `Use at most ${MAX_NAME_LENGTH} characters.`;
  if (CONTROL.test(v)) return "Use letters, numbers and punctuation only — no line breaks or tabs.";
  return null;
}

/** null when `file` looks importable, else what to fix (the server checks again). */
export function checkImportFile(file) {
  if (!file) return "Choose a file to import.";
  const name = String(file.name || "").toLowerCase();
  if (!IMPORT_EXTENSIONS.some((ext) => name.endsWith(ext))) return "Choose an Excel (.xlsx, .xlsm) or CSV file.";
  if (typeof file.size === "number" && file.size > MAX_IMPORT_MB * 1024 * 1024) {
    return `That file is larger than ${MAX_IMPORT_MB} MB.`;
  }
  return null;
}

const ERROR_TEXT = {
  stale_catalog: STALE_CATALOG,
  invalid_name: "Use 1 to 120 characters, without line breaks or tabs.",
  unsupported_file: "Choose an Excel (.xlsx, .xlsm) or CSV file.",
  unreadable_file: "Couldn't read that file. Export it again from ACC as Excel, with all columns.",
  sync_running: "A submittal sync is running — try again in a minute. Nothing was changed.",
};

// The ACC export import waits for no sync: a running one (any kind) answers 409 `sync_running`.
export const IMPORT_SYNC_RUNNING = "A sync is running; try again in a minute.";

/** User-facing text for a failed ACC export import (preview or apply). */
export function importErrorText(err, fallback) {
  if (err?.body?.error === "sync_running") return IMPORT_SYNC_RUNNING;
  return errorText(err, fallback);
}

/** User-facing text for a Fields failure; `fallback` for anything unrecognised. */
export function errorText(err, fallback = "Couldn't save that change — please try again.") {
  const body = err?.body;
  const code = body?.error;
  if (code === "duplicate_name") {
    const name = isText(body.name) ? scrubIds(body.name.trim()) : "";
    const what = body.what === "option" ? "option" : "field";
    return name ? `Another ${what} is already called "${name}"` : `Another ${what} already has that name.`;
  }
  if (code === "file_too_large") return `That file is larger than ${count(body.maxMb) || MAX_IMPORT_MB} MB.`;
  if (code === "export_too_large") {
    const rows = count(body.maxRows);
    return `That export has too many rows to read${rows ? ` (at most ${rows.toLocaleString("en-US")})` : ""}. Export only the RFI log from ACC.`;
  }
  if (code && ERROR_TEXT[code]) return ERROR_TEXT[code];
  if (err instanceof NotFoundError) return "That field is no longer in the list — reload to see the latest.";
  return describeSetupError(err, fallback);
}

/**
 * The fields API isn't on this server yet (a 404 with no error code: the route doesn't exist).
 * An unknown project answers 404 too, but the setup page only opens for a known project.
 */
export function isFieldsUnavailable(err) {
  return err instanceof NotFoundError && !err.body?.error;
}

const isStale = (err) => err?.status === 409 && err?.body?.error === "stale_catalog";

/** How a field (or one of `field`'s options) is named for screen readers. */
export function itemLabel(row, field = null) {
  const usage = row.usage ? ` (${row.usage})` : "";
  if (field) return row.unnamed ? `${row.title} of ${field.title}${usage}` : `${row.title} in ${field.title}`;
  return row.unnamed ? `${row.title}${usage}` : row.title;
}

/** The toast after a saved change: `change` is {name} or {hidden}; `title` the row's title before it. */
export function savedText(change, title) {
  if ("hidden" in change) {
    return change.hidden
      ? `“${title}” is hidden from tables, the RFI panel and exports.`
      : `“${title}” shows in tables, the RFI panel and exports again.`;
  }
  return change.name ? `Saved the name “${change.name}”.` : `Cleared the name you gave “${title}”.`;
}

/** Request path for a field, or for one of its options (another kind than RFIs adds `?kind=`). */
export function fieldPath(key, optionId, kind = DEFAULT_KIND) {
  const base = `/fields/${encodeURIComponent(key)}`;
  const path = optionId == null ? base : `${base}/options/${encodeURIComponent(optionId)}`;
  return normalizeKind(kind) === DEFAULT_KIND ? path : `${path}?${kindParam(kind)}`;
}

/**
 * PATCH a field/option change with the catalog version the editor holds. On a 409
 * `stale_catalog` the fresh catalog from the answer is adopted and the same change sent once
 * more. Resolves to {catalog, retried}; rejects with the last error. `onStale(catalog)` lets the
 * caller show the fresh list even if the retry then fails.
 */
export async function patchCatalog(api, path, change, version, { timeoutMs, onStale } = {}) {
  try {
    const raw = await api.patch(path, { ...change, version }, { timeoutMs });
    return { catalog: normalizeCatalog(raw), retried: false };
  } catch (err) {
    const fresh = isStale(err) ? normalizeCatalog(err.body.catalog) : null;
    if (!fresh) throw err;
    onStale?.(fresh);
    const raw = await api.patch(path, { ...change, version: fresh.version }, { timeoutMs });
    return { catalog: normalizeCatalog(raw), retried: true };
  }
}
