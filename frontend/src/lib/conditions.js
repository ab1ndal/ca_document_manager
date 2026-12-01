// Conditions (filters, scope, base filters, received definition): the editor's pure
// view-model. A condition is `{v: 1, kind: "rfi", root}`; a node is a group `{all|any|none:
// [...], label?}` or a leaf `{field, op, values?, value?, tag?, match?, label?}`. A path is the
// list of child indexes from the root group ([] = root). Input schema = GET
// /conditions/schema JSON. Fields, options, people and tag sets are shown by name only; the
// server's `validate` stays authoritative, `clientErrors` only catches what the editor can.

import { formatDate } from "./dates.js";
import { isOpaqueId } from "./fieldCatalog.js";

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

export function emptyCondition() {
  return { v: 1, kind: "rfi", root: { all: [] } };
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
  const name = schemaField(key, schema)?.name;
  return isName(name) ? name.trim() : UNNAMED_FIELD;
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
