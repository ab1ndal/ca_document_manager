// Conditions (filters, scope, base filters, received definition): the editor's pure
// view-model. A condition is `{v: 1, kind: "rfi", root}`; a node is a group `{all|any|none:
// [...], label?}` or a leaf `{field, op, values?, value?, tag?, match?, label?}`. A path is the
// list of child indexes from the root group ([] = root). Input schema = GET
// /conditions/schema JSON. Fields, options, people and tag sets are shown by name only; the
// server's `validate` stays authoritative, `clientErrors` only catches what the editor can.

import { formatDate } from "./dates.js";
import { isOpaqueId } from "./fieldCatalog.js";
import { DEFAULT_KIND, KIND_UI, normalizeKind } from "./itemKinds.js";
import { displayFieldName } from "./fieldNames.js";

export const GROUP_WORDS = { all: "All of", any: "Any of", none: "None of" };
const GROUP_OPS = Object.keys(GROUP_WORDS);

// "…" stands for the leaf's number of days; {Tag} and {values} for the tag set and its values.
export const OP_WORDS = {
  in: "is any of",
  has_value: "has any value",
  is_empty: "is empty",
  overdue: "is overdue",
  within_next_days: "is within the next … days",
  within_last_days: "was within the last … days",
  more_than_days_ago: "is more than … days ago",
  before: "is before",
  after: "is after",
  more_than: "more than … days",
  at_most: "at most … days",
  contains: "contains any of",
  has_tag: {
    clean: "has tag {Tag} {values}",
    any: "has tag {Tag} {values}, incl. misspellings",
    other: "has a different {Tag} tag",
    none: "has no {Tag} tag",
  },
};

// Limits (same as the server's).
const MAX_DEPTH = 4;
const MAX_LEAVES = 50;
const MAX_VALUES = 200;

const UNNAMED_FIELD = "Unnamed field";
const UNNAMED_OPTION = "Unnamed option";
const unknownText = (n) => (n === 1 ? "1 value is no longer known" : `${n} values are no longer known`);

// Which operators take a list of values, a number of days, or a date (short names as in the
// server's messages).
const LIST_OPS = new Set(["in", "contains"]);
const DAYS_OPS = {
  within_next_days: "within next days",
  within_last_days: "within last days",
  more_than_days_ago: "more than days ago",
  more_than: "more than",
  at_most: "at most",
};
const DATE_OPS = new Set(["before", "after"]);
const TAG_MATCHES = Object.keys(OP_WORDS.has_tag);
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isName = (s) => typeof s === "string" && s.trim() !== "" && !isOpaqueId(s.trim());

/** An empty condition of `kind` (RFIs by default): matches every item. */
export function emptyCondition(kind = DEFAULT_KIND) {
  return { v: 1, kind: normalizeKind(kind), root: { all: [] } };
}

/** {op, children} of a group node, or null for a leaf. */
export function nodeGroup(node) {
  if (!isObject(node)) return null;
  const op = GROUP_OPS.find((k) => Array.isArray(node[k]));
  return op ? { op, children: node[op] } : null;
}

// Copy-on-write along `path`: `edit(node)` returns the replacement for the node at `path`.
function editAt(node, path, edit) {
  if (path.length === 0) return edit(node);
  const group = nodeGroup(node);
  const [i, ...rest] = path;
  if (!group || !Number.isInteger(i) || i < 0 || i >= group.children.length) {
    throw new Error("No condition at that path");
  }
  const children = group.children.slice();
  children[i] = editAt(children[i], rest, edit);
  return { ...node, [group.op]: children };
}

const editCondition = (cond, path, edit) => ({ ...cond, root: editAt(cond.root, path, edit) });

function editGroup(cond, path, edit) {
  return editCondition(cond, path, (node) => {
    const group = nodeGroup(node);
    if (!group) throw new Error("Not a group");
    return edit(node, group);
  });
}

/** Append a blank rule to the group at `path`. */
export function addLeaf(cond, path) {
  return editGroup(cond, path, (node, g) => ({ ...node, [g.op]: [...g.children, { field: null, op: null }] }));
}

/** Append an empty group (`op` = all | any | none) to the group at `path`. */
export function addGroup(cond, path, op) {
  return editGroup(cond, path, (node, g) => ({ ...node, [g.op]: [...g.children, { [op]: [] }] }));
}

/** Remove the node at `path` (not the root). */
export function removeNode(cond, path) {
  if (path.length === 0) throw new Error("The root group cannot be removed");
  const parent = path.slice(0, -1);
  const i = path[path.length - 1];
  return editGroup(cond, parent, (node, g) => {
    if (i < 0 || i >= g.children.length) throw new Error("No condition at that path");
    return { ...node, [g.op]: g.children.filter((_, j) => j !== i) };
  });
}

/** Merge `patch` into the rule at `path`. */
export function updateLeaf(cond, path, patch) {
  return editCondition(cond, path, (node) => {
    if (!isObject(node) || nodeGroup(node)) throw new Error("Not a rule");
    return { ...node, ...patch };
  });
}

/** Switch the group at `path` to `op` (all | any | none), keeping its children and label. */
export function setGroupOp(cond, path, op) {
  return editGroup(cond, path, (node, g) => {
    const rest = { ...node };
    delete rest[g.op];
    return { [op]: g.children, ...rest };
  });
}

const schemaField = (key, schema) =>
  (Array.isArray(schema?.fields) ? schema.fields : []).find((f) => f?.key === key) ?? null;

const fieldName = (key, schema) => {
  const field = schemaField(key, schema);
  return isName(field?.name) ? displayFieldName(field.name.trim(), field.nameSource) : UNNAMED_FIELD;
};

const tagSet = (id, schema) =>
  (Array.isArray(schema?.tagSets) ? schema.tagSets : []).find((t) => t?.id === id) ?? null;

/** The operators the editor offers for `field` (the schema's, worded by this app). */
export function operatorsFor(field, schema) {
  const ops = schemaField(field, schema)?.operators;
  return Array.isArray(ops) ? ops.filter((op) => op in OP_WORDS) : [];
}

const isDays = (v) => Number.isInteger(v) && v >= 0;

function isDate(v) {
  const m = typeof v === "string" ? DATE_RE.exec(v) : null;
  if (!m) return false;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return d.getUTCFullYear() === +m[1] && d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3];
}

function leafError(leaf, schema) {
  if (!leaf.field) return "Choose a field";
  const name = fieldName(leaf.field, schema);
  const values = Array.isArray(leaf.values) ? leaf.values : [];
  if (values.length > MAX_VALUES) return `${name}: at most ${MAX_VALUES} values`;
  // A field the schema doesn't list (hidden or no longer known) still evaluates on the server.
  if (!schemaField(leaf.field, schema)) return null;
  if (!operatorsFor(leaf.field, schema).includes(leaf.op)) return `${name}: choose what to check`;
  if (leaf.op in DAYS_OPS && !isDays(leaf.value)) return `${name}: '${DAYS_OPS[leaf.op]}' needs a number of days`;
  if (DATE_OPS.has(leaf.op) && !isDate(leaf.value)) return `${name}: '${leaf.op}' needs a date`;
  if (LIST_OPS.has(leaf.op) && values.length === 0) return `${name}: choose at least one value`;
  if (leaf.op === "has_tag") {
    if (!leaf.tag) return `${name}: choose a tag`;
    const set = tagSet(leaf.tag, schema);
    if (!set) return `${name}: that tag set no longer exists`;
    if (!TAG_MATCHES.includes(leaf.match)) return `${name}: choose how the tag must match`;
    if (leaf.match !== "none" && values.length === 0) return `${name}: choose at least one value`;
    const tagName = isName(set.name) ? set.name.trim() : "This tag set";
    if (values.some((v) => !Number.isInteger(v) || v < set.from || v > set.to)) {
      return `${name}: ${tagName} tags go from ${set.from} to ${set.to}`;
    }
  }
  return null;
}

/**
 * What the editor can tell is wrong: [{path, message}] (empty = nothing found). The root
 * group is depth 1; `requireLeaf` for base filters, scope, received and highlight rules.
 */
export function clientErrors(cond, schema, { requireLeaf = false } = {}) {
  const errors = [];
  let leafCount = 0;
  let tooDeep = false;
  const walk = (node, path, depth) => {
    const group = nodeGroup(node);
    if (group) {
      if (depth > MAX_DEPTH) tooDeep = true;
      group.children.forEach((child, i) => walk(child, [...path, i], depth + 1));
      return;
    }
    leafCount += 1;
    const message = isObject(node) ? leafError(node, schema) : "Choose a field";
    if (message) errors.push({ path, message });
  };
  walk(cond?.root ?? { all: [] }, [], 1);
  if (tooDeep) errors.unshift({ path: [], message: `Groups can be nested at most ${MAX_DEPTH} deep` });
  if (leafCount > MAX_LEAVES) errors.unshift({ path: [], message: `A condition can have at most ${MAX_LEAVES} rules` });
  if (requireLeaf && leafCount === 0) errors.unshift({ path: [], message: "Add at least one condition" });
  return errors;
}

// Names of a leaf's values; values with no known name are counted, never shown.
function valueNames(leaf, field, schema) {
  const values = Array.isArray(leaf.values) ? leaf.values : [];
  const names = [];
  let unknown = 0;
  for (const value of values) {
    const name = valueName(value, leaf.field, field, schema);
    if (name == null) unknown += 1;
    else names.push(name);
  }
  if (unknown) names.push(unknownText(unknown));
  return names.join(", ");
}

function valueName(value, key, field, schema) {
  if (isObject(value)) {
    if (value.ref === "connection") {
      const name = schema?.connection?.name;
      return isName(name) ? name : "The connected ACC account";
    }
    const person = (schema?.people ?? []).find((p) => p?.id === value.person);
    return isName(person?.name) ? person.name : null;
  }
  if (key === "status") {
    for (const group of schema?.statusGroups ?? []) {
      const status = (group?.statuses ?? []).find((s) => s?.id === value);
      if (status) return isName(status.name) ? status.name : null;
    }
    return null;
  }
  const option = (Array.isArray(field?.options) ? field.options : []).find((o) => o?.id === value);
  if (!option) return null;
  return isName(option.name) ? option.name : UNNAMED_OPTION;
}

function tagText(leaf, schema) {
  const set = tagSet(leaf.tag, schema);
  if (!set) return "checks a tag set that no longer exists";
  const template = OP_WORDS.has_tag[leaf.match] ?? OP_WORDS.has_tag.clean;
  const values = (Array.isArray(leaf.values) ? leaf.values : []).join(", ");
  return template
    .replace("{Tag}", isName(set.name) ? set.name.trim() : "this")
    .replace("{values}", values)
    .replace(/ {2,}/g, " ")
    .trim();
}

/** A rule in plain words: "Status is any of Open, Closed". Names only, never ids. */
export function leafText(leaf, schema) {
  if (isName(leaf?.label)) return leaf.label.trim();
  const name = fieldName(leaf?.field, schema);
  const field = schemaField(leaf?.field, schema);
  const op = leaf?.op;
  if (op === "has_tag") return `${name} ${tagText(leaf, schema)}`;
  const words = typeof OP_WORDS[op] === "string" ? OP_WORDS[op] : "";
  if (!words) return name;
  if (op in DAYS_OPS) return `${name} ${words.replace("…", String(leaf.value ?? "…"))}`;
  if (DATE_OPS.has(op)) return `${name} ${words} ${formatDate(leaf.value)}`;
  if (op === "contains") {
    const phrases = (Array.isArray(leaf.values) ? leaf.values : []).map((p) => `“${p}”`).join(", ");
    return `${name} ${words} ${phrases}`;
  }
  if (op === "in") return `${name} ${words} ${valueNames(leaf, field, schema)}`;
  return `${name} ${words}`;
}

// ---------------------------------------------------------------------------------------------
// Editor helpers: what each control offers and how a choice changes the rule. Components render
// these lists as they are; keys are list keys only, never shown.

/** What value control an operator needs: "list" | "phrases" | "days" | "date" | "tag" | "none". */
export function opInput(op) {
  if (op === "contains") return "phrases";
  if (op === "in") return "list";
  if (op in DAYS_OPS) return "days";
  if (DATE_OPS.has(op)) return "date";
  if (op === "has_tag") return "tag";
  return "none";
}

/** Whether a group may be added inside the group at `path` (root = depth 1, at most 4). */
export const canAddGroup = (path) => (Array.isArray(path) ? path.length : 0) + 2 <= MAX_DEPTH;

/** Stable string for a path ("" = root), for list keys and error lookup. */
export const pathKey = (path) => (Array.isArray(path) ? path.join(".") : "");

/** clientErrors as {pathKey: [message]}. */
export function errorsByPath(errors) {
  const out = {};
  for (const e of Array.isArray(errors) ? errors : []) {
    const k = pathKey(e?.path);
    (out[k] ??= []).push(e.message);
  }
  return out;
}

/** The group selector's choices: [{op, label}]. */
export const GROUP_CHOICES = GROUP_OPS.map((op) => ({ op, label: GROUP_WORDS[op] }));

/** The flat editor's root switch: "match [all / any] of". "None of" needs Advanced: groups. */
export const FLAT_MATCH_CHOICES = [
  { op: "all", label: "all" },
  { op: "any", label: "any" },
];

/**
 * Whether a condition fits the flat editor: the root combines with all / any and holds
 * conditions only (no groups). Anything else opens with "Advanced: groups" on, never flattened.
 */
export function isFlatCondition(cond) {
  const g = nodeGroup(cond?.root);
  if (!g || !FLAT_MATCH_CHOICES.some((c) => c.op === g.op)) return false;
  return g.children.every((c) => !nodeGroup(c));
}

/** The flat editor's lead words, e.g. "Show RFIs that match". */
export const flatLead = (kind) => `Show ${KIND_UI[normalizeKind(kind)].nounPlural} that match`;

/** Whether a tag row can drop its tag-set select: one tag set, and the row already uses it. */
export function onlyTagSet(leaf, schema) {
  const sets = tagSetChoices(schema);
  return sets.length === 1 && leaf?.tag === sets[0].id;
}

const OP_CHOICE_WORDS = { has_tag: "has a tag" };

/**
 * The operator select's choices for a field: [{op, label}]. Day operators are worded up to
 * the number ("is within the next"); `daysSuffix` gives the words after it.
 */
export function opChoices(field, schema) {
  return operatorsFor(field, schema).map((op) => ({
    op,
    label: OP_CHOICE_WORDS[op] ?? OP_WORDS[op].split("…")[0].trim(),
  }));
}

/** The words after a day operator's number: "days", "days ago". */
export const daysSuffix = (op) => (op in DAYS_OPS ? OP_WORDS[op].split("…")[1].trim() : "");

/** How a tag must match: [{match, label}] (worded to follow "{Tag} tag"). */
export const TAG_MATCH_CHOICES = [
  { match: "clean", label: "is any of" },
  { match: "any", label: "is any of, incl. misspellings" },
  { match: "other", label: "is a different value" },
  { match: "none", label: "is missing" },
];

/** The tag set select's choices: [{id, name}] (an unnamed set reads "Unnamed tag set"). */
export function tagSetChoices(schema) {
  return (Array.isArray(schema?.tagSets) ? schema.tagSets : [])
    .filter((t) => t && typeof t.id === "string")
    .map((t) => ({ id: t.id, name: isName(t.name) ? t.name.trim() : "Unnamed tag set" }));
}

/**
 * The field picker's choices: visible, named fields that have operators, as [{key, name}]. A
 * field the rule already uses but the picker can't offer is listed first with `unavailable`.
 */
export function fieldChoices(schema, currentKey) {
  const list = (Array.isArray(schema?.fields) ? schema.fields : [])
    .filter((f) => f && typeof f.key === "string" && !f.hidden && isName(f.name) && operatorsFor(f.key, schema).length)
    .map((f) => ({ key: f.key, name: displayFieldName(f.name.trim(), f.nameSource) }));
  if (currentKey && !list.some((f) => f.key === currentKey)) {
    list.unshift({ key: currentKey, name: fieldName(currentKey, schema), unavailable: true });
  }
  return list;
}

const CLEARED = { op: null, values: undefined, value: undefined, tag: undefined, match: undefined, label: undefined };

/** Patch for choosing `key` as the rule's field: its first operator, no values yet. */
export function changeField(leaf, key, schema) {
  if (leaf?.field === key) return {};
  const first = operatorsFor(key, schema)[0] ?? null;
  return { ...CLEARED, field: key, ...(first ? changeOp({ field: key }, first, schema) : {}) };
}

/** Patch for choosing operator `op`; values are kept while the kind of value stays the same. */
export function changeOp(leaf, op, schema) {
  if (leaf?.op === op) return {};
  const before = opInput(leaf?.op);
  const after = opInput(op);
  const patch = { op, label: undefined };
  if (before !== after) {
    patch.values = after === "list" || after === "phrases" || after === "tag" ? [] : undefined;
    patch.value = undefined;
    patch.tag = undefined;
    patch.match = undefined;
  }
  if (after === "tag" && !leaf?.tag) {
    patch.tag = tagSetChoices(schema)[0]?.id;
    patch.match = "clean";
  }
  return patch;
}

/** Patch for choosing a tag set; values outside its range would no longer fit, so they go. */
export function changeTagSet(leaf, id) {
  return leaf?.tag === id ? {} : { tag: id, values: [], label: undefined };
}

/** Patch for choosing how a tag must match; "is missing" takes no values. */
export function changeMatch(leaf, match) {
  return match === "none" ? { match, values: [], label: undefined } : { match, label: undefined };
}

/** List key of a value: people are objects, everything else a string or a number. */
export function valueKey(value) {
  if (isObject(value)) return value.ref ? `ref:${value.ref}` : `person:${value.person}`;
  return `${typeof value}:${value}`;
}

const tagValueName = (set, n) => `${set && isName(set.name) ? `${set.name.trim()} ` : ""}${n}`;

/**
 * What the value picker offers for a rule: [{key, value, name, group?}]. Statuses by group,
 * people with the connected ACC account first, named non-hidden options, tag values.
 */
/** Under a status whose RFIs are in no view (draft, void: the schema's `ignored`). */
export const IGNORED_STATUS_HINT = "Not listed in views";

export function valueChoices(leaf, schema) {
  if (leaf?.op === "has_tag") {
    const set = tagSet(leaf.tag, schema);
    if (!set || !Number.isInteger(set.from) || !Number.isInteger(set.to) || set.to - set.from > 999) return [];
    const out = [];
    for (let n = set.from; n <= set.to; n += 1) out.push({ key: valueKey(n), value: n, name: tagValueName(set, n) });
    return out;
  }
  const field = schemaField(leaf?.field, schema);
  if (!field) return [];
  if (leaf.field === "status") {
    return (schema?.statusGroups ?? []).flatMap((g) =>
      (g?.statuses ?? [])
        .filter((s) => isName(s?.name))
        .map((s) => ({
          key: valueKey(s.id),
          value: s.id,
          name: s.name.trim(),
          group: isName(g?.name) ? g.name.trim() : undefined,
          ...(s.ignored ? { hint: IGNORED_STATUS_HINT } : {}),
        }))
    );
  }
  if (field.valueKind === "people") {
    const connection = { ref: "connection" };
    return [
      { key: valueKey(connection), value: connection, name: valueName(connection, leaf.field, field, schema) },
      ...(schema?.people ?? [])
        .filter((p) => p && isName(p.name))
        .map((p) => ({ key: valueKey({ person: p.id }), value: { person: p.id }, name: p.name.trim() })),
    ];
  }
  return (Array.isArray(field.options) ? field.options : [])
    .filter((o) => o && !o.hidden && isName(o.name))
    .map((o) => ({ key: valueKey(o.id), value: o.id, name: o.name.trim() }));
}

/**
 * The rule's chosen values for display: {chips: [{key, value, name}], unknown: {count, text}}.
 * Values with no known name are counted, never shown (`text` is the exact copy).
 */
export function chosenValues(leaf, schema) {
  const values = Array.isArray(leaf?.values) ? leaf.values : [];
  const field = schemaField(leaf?.field, schema);
  const set = leaf?.op === "has_tag" ? tagSet(leaf.tag, schema) : null;
  const chips = [];
  let count = 0;
  for (const value of values) {
    let name;
    if (leaf?.op === "contains") name = typeof value === "string" ? `“${value}”` : null;
    else if (leaf?.op === "has_tag") name = Number.isInteger(value) ? tagValueName(set, value) : null;
    else name = valueName(value, leaf?.field, field, schema);
    if (name == null) count += 1;
    else chips.push({ key: valueKey(value), value, name });
  }
  return { chips, unknown: { count, text: count ? unknownText(count) : "" } };
}

/** Patch adding or removing `value` from the rule's values. */
export function toggleValue(leaf, value) {
  const values = Array.isArray(leaf?.values) ? leaf.values : [];
  const key = valueKey(value);
  const has = values.some((v) => valueKey(v) === key);
  return { values: has ? values.filter((v) => valueKey(v) !== key) : [...values, value], label: undefined };
}

/** Patch dropping the values `chosenValues` counts as no longer known. */
export function dropUnknownValues(leaf, schema) {
  const known = new Set(chosenValues(leaf, schema).chips.map((c) => c.key));
  const values = Array.isArray(leaf?.values) ? leaf.values : [];
  return { values: values.filter((v) => known.has(valueKey(v))), label: undefined };
}

/** Patch adding a typed phrase to a "contains" rule, or null when it is empty or already listed. */
export function addPhrase(leaf, text) {
  const phrase = String(text ?? "").trim().replace(/\s+/g, " ");
  const values = Array.isArray(leaf?.values) ? leaf.values : [];
  if (!phrase || values.some((v) => String(v).toLowerCase() === phrase.toLowerCase())) return null;
  return { values: [...values, phrase], label: undefined };
}

/** Patch for a typed number of days: "" clears it; anything else that isn't whole stays as typed. */
export function daysPatch(text) {
  const t = String(text ?? "").trim();
  if (t === "") return { value: undefined, label: undefined };
  return { value: /^\d+$/.test(t) ? Number(t) : t, label: undefined };
}

/** Patch for a picked date ("YYYY-MM-DD" from a date input; "" clears it). */
export const datePatch = (text) => ({ value: text ? String(text) : undefined, label: undefined });

/** Picker search: choices whose name (or group) contains every typed word, case-insensitive. */
export function filterChoices(choices, query) {
  const list = Array.isArray(choices) ? choices : [];
  const words = String(query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return list;
  return list.filter((c) => {
    const hay = `${c.name} ${c.group ?? ""}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

/**
 * A condition for reading: [{depth, text, group?}] — groups as "All of", rules via `leafText`.
 * A root with no rules reads `emptyText`.
 */
export function conditionLines(cond, schema, emptyText = "All RFIs in scope") {
  const root = cond?.root;
  const rootGroup = nodeGroup(root);
  if (!rootGroup || rootGroup.children.length === 0) return [{ depth: 0, text: emptyText }];
  const lines = [];
  const walk = (node, depth) => {
    const g = nodeGroup(node);
    if (!g) {
      lines.push({ depth, text: isObject(node) ? leafText(node, schema) : UNNAMED_FIELD });
      return;
    }
    const label = isName(node.label) ? ` (${node.label.trim()})` : "";
    lines.push({ depth, text: `${GROUP_WORDS[g.op]}${label}`, group: true });
    g.children.forEach((c) => walk(c, depth + 1));
  };
  walk(root, 0);
  return lines;
}
