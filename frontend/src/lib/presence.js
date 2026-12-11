// Live presence on the client (spec docs/superpowers/specs/2026-12-11-live-presence-design.md):
// the presence map kept from the view's stream, person colours, the body a tab sends, the
// outline CSS of the table and the "Here now" bar. Pure, no I/O. People are named by display
// name only ("A teammate" without one); rows by their label; never ids or session keys.
import { TEAMMATE, lockFor } from "@/lib/cellLocks";

/** At most one send per this many ms (the trailing send keeps the latest position). */
export const PRESENCE_THROTTLE_MS = 250;
/** While visible and live, the position is re-sent this often (the server ages out at 30 s). */
export const PRESENCE_HEARTBEAT_MS = 10000;

const KEY_RE = /^[A-Za-z0-9_:.~-]{1,96}$/;
const LABEL_MAX = 40;

/**
 * Eight outline colours, each >= 4.5:1 against white (the tag's white text on them too), so an
 * outline reads on every row tint. Same person = same colour on every screen.
 */
export const PRESENCE_PALETTE = [
  { outline: "#2563eb", name: "blue" },
  { outline: "#e11d48", name: "rose" },
  { outline: "#047857", name: "emerald" },
  { outline: "#b45309", name: "amber" },
  { outline: "#7c3aed", name: "violet" },
  { outline: "#0e7490", name: "cyan" },
  { outline: "#a21caf", name: "fuchsia" },
  { outline: "#c2410c", name: "orange" },
];

/** The colour of a person (the server's 8-hex `person`); collisions are acceptable. */
export function personColor(person) {
  const n = typeof person === "string" && /^[0-9a-f]{1,8}$/i.test(person) ? parseInt(person, 16) : 0;
  return PRESENCE_PALETTE[n % PRESENCE_PALETTE.length];
}

// ------------------------------------------------------------------ state

export const initialPresence = {};

const validEntry = (e) => !!e && typeof e === "object" && typeof e.key === "string" && e.key;

/**
 * The others in this view: session key -> entry {key, person, name, item, label, column, where,
 * otherTab}, in update order (the latest last). Actions: `clear` (every `hello`), `event {data}`
 * (a `presence` frame: `entries`, a `leave` entry removes, `snapshot: true` replaces all).
 * Unchanged state keeps its identity.
 */
export function presenceReducer(state, action) {
  const cur = state || initialPresence;
  if (action?.type === "clear") return Object.keys(cur).length ? initialPresence : cur;
  if (action?.type !== "event") return cur;
  const entries = Array.isArray(action.data?.entries) ? action.data.entries.filter(validEntry) : null;
  if (!entries) return cur;
  if (!entries.length && !action.data.snapshot) return cur;
  const next = action.data.snapshot ? {} : { ...cur };
  for (const e of entries) {
    delete next[e.key]; // re-inserted last: the latest update is last
    if (!e.leave) next[e.key] = e;
  }
  return next;
}

// ------------------------------------------------------------------ sending

const cleanKey = (k) => (typeof k === "string" && KEY_RE.test(k) ? k : null);
function cleanLabel(text) {
  if (typeof text !== "string") return null;
  // printable only, as the server's str.isprintable (other spaces, format and control
  // characters -> a space); at most 40 code points, never half a surrogate pair
  const t = Array.from(text.replace(/[\p{C}\p{Z}]/gu, " ")).slice(0, LABEL_MAX).join("");
  return t.trim() ? t : null;
}

/** The POST body for a position (or a leave): only what the server accepts, else null. */
export function presenceBody({ session, item, label, column, where, leave }) {
  if (leave) return { session, leave: true };
  return { session, item: cleanKey(item), label: cleanLabel(label), column: cleanKey(column), where };
}

// ------------------------------------------------------------------ table outlines

/** "item|column" -> entries on that cell (the panel is shown on the number column). */
export function cellPresence(state, numberKey) {
  const out = new Map();
  for (const e of Object.values(state || {})) {
    if (e.otherTab || !e.item) continue;
    const col = e.where === "panel" ? numberKey : e.column;
    if (!col) continue;
    const k = `${e.item}|${col}`;
    if (!out.has(k)) out.set(k, []);
    out.get(k).push(e);
  }
  return out;
}

/** A CSS string literal body: every character outside [A-Za-z0-9 _+-] hex-escaped. */
const cssStr = (s) =>
  Array.from(String(s ?? ""))
    .map((ch) => (/[A-Za-z0-9 _+-]/.test(ch) ? ch : `\\${ch.codePointAt(0).toString(16)} `))
    .join("");

const firstName = (name) => {
  const n = typeof name === "string" ? name.trim() : "";
  return n ? n.split(/\s+/)[0] : TEAMMATE;
};

/**
 * The outlines as CSS: one rule per occupied cell on AG Grid's `row-id` / `col-id` attributes
 * (a presence change restyles, never re-renders a row). Tag = the latest person's first name,
 * "+N" for the others there; no tag when someone else holds the cell's lock (its chip names
 * the editor). `scope` = a selector prefix (the table's root), so no other grid is touched.
 */
export function presenceCss(state, { numberKey, locks, scope = "", now = Date.now() } = {}) {
  const rules = [];
  for (const [k, list] of cellPresence(state, numberKey)) {
    const cut = k.indexOf("|");
    const item = k.slice(0, cut);
    const col = k.slice(cut + 1);
    const top = list[list.length - 1];
    const color = personColor(top.person).outline;
    const sel = `${scope ? `${scope} ` : ""}.ag-row[row-id="${cssStr(item)}"] .ag-cell[col-id="${cssStr(col)}"]`;
    rules.push(`${sel} { outline: 2px solid ${color}; outline-offset: -2px; }`);
    const lock = lockFor(locks, item, col, now);
    if (lock && !lock.you) continue;
    const text = `${firstName(top.name)}${list.length > 1 ? ` +${list.length - 1}` : ""}`;
    rules.push(
      `${sel}::after { content: "${cssStr(text)}"; position: absolute; top: 0; right: 0; z-index: 2; ` +
        `max-width: 90%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; padding: 0 4px; ` +
        `font-size: 10px; line-height: 14px; font-weight: 600; color: #fff; background: ${color}; ` +
        `border-bottom-left-radius: 4px; pointer-events: none; }`
    );
  }
  return rules.join("\n");
}

// ------------------------------------------------------------------ "Here now" bar

/**
 * One chip per person (their latest position), in update order; this person's own other tabs
 * are one chip with `you: true`. -> [{person, name, entry, you}]
 */
export function barPeople(state) {
  const by = new Map();
  for (const e of Object.values(state || {})) {
    const id = e.otherTab ? "__you" : e.person || e.key;
    by.delete(id);
    by.set(id, { person: e.person, name: e.name, entry: e, you: !!e.otherTab });
  }
  return [...by.values()];
}

/** Up to two initials of a name ("?" without one). */
export function presenceInitials(name) {
  const parts = typeof name === "string" ? name.trim().split(/\s+/).filter(Boolean) : [];
  if (!parts.length) return "?";
  const first = parts[0][0];
  return (parts.length > 1 ? first + parts[parts.length - 1][0] : first).toUpperCase();
}

/**
 * The chip's tooltip: "Ana Ruiz · RFI 06090 · Engr", "Ana Ruiz · on RFI 06090" (detail panel),
 * "... · not in this list" (a row this list doesn't show), "You (other tab) · ...".
 */
export function presenceTip({ name, you = false, label, noun, columnName, where, inList }) {
  const who = you ? "You (other tab)" : typeof name === "string" && name.trim() ? name.trim() : TEAMMATE;
  if (!label) return `${who} · in this view`;
  const row = noun ? `${noun} ${label}` : label;
  const parts = [who, where === "panel" ? `on ${row}` : row];
  if (!inList) parts.push("not in this list");
  else if (where !== "panel" && columnName && !you) parts.push(columnName);
  return parts.join(" · ");
}
