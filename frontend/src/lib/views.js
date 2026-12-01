// Saved views (GET /views JSON): listing shape, mode gate, picker grouping, Save as rules, the
// cached listing for first paint, the rows URL and the debounced Try-it runner. The view picker
// replaces the Increment select only when the project's mode is "conditions".

import { isAbortError, viewPath } from "./api.js";
import { isOpaqueId } from "./fieldCatalog.js";
import { can } from "./projects.js";
import { describeSetupError } from "./setup.js";
import { projectKey } from "./viewCache.js";

const CACHE_KIND = "views";
const MAX_EXAMPLES = 10;

export const SHARED_REASON = "You can save views for yourself. Sharing needs permission to edit rules.";

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isView = (v) => isObject(v) && typeof v.id === "string" && v.id && typeof v.name === "string";

/** GET /views JSON -> {mode, canCreateShared, views}, or null when the shape is wrong. */
export function normalizeViews(raw) {
  if (!isObject(raw) || typeof raw.mode !== "string" || !Array.isArray(raw.views)) return null;
  return { mode: raw.mode, canCreateShared: raw.canCreateShared === true, views: raw.views.filter(isView) };
}

/** Whether the project serves views (the View picker); a missing listing means no. */
export const isConditionsMode = (listing) => listing?.mode === "conditions";

const byName = (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });

/** Picker groups: `shared` by position, `mine` (private) by name. */
export function groupViews(views) {
  const list = Array.isArray(views) ? views : [];
  return {
    shared: list.filter((v) => v.visibility === "shared").sort((a, b) => (a.position ?? 0) - (b.position ?? 0)),
    mine: list.filter((v) => v.visibility === "private").sort(byName),
  };
}

/** Whether "Everyone on the project" is offered in Save as, and why not. */
export function saveAsOptions(project, listing) {
  const canShared = listing ? listing.canCreateShared === true : can(project, "edit_rules");
  return { canShared, sharedReason: canShared ? null : SHARED_REASON };
}

export function readCachedViews(projectId) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, CACHE_KIND));
    return raw ? normalizeViews(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function saveCachedViews(projectId, listing) {
  const next = normalizeViews(listing);
  if (!next) return;
  try {
    localStorage.setItem(projectKey(projectId, CACHE_KIND), JSON.stringify(next));
  } catch {
    /* storage full or blocked: the in-memory listing still applies */
  }
}

/** Project-relative rows URL of a view, with the search box text and the columns' fields. */
export function viewRowsUrl(id, q, fields) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (fields && fields.length) params.set("fields", fields.join(","));
  const qs = params.toString();
  return `${viewPath(id)}/rows${qs ? `?${qs}` : ""}`;
}

/**
 * Try it: `run(body, onResult)` posts `body` to /conditions/try `delayMs` after the last call,
 * aborting the request before it; only the latest reply reaches `onResult` as {result} or
 * {error} (aborts are silent). `cancel()` drops the pending run and the request in flight.
 * api: the project-scoped wrapper (api.forProject(id)).
 */
export function createTryIt(api, { delayMs = 400 } = {}) {
  let timer = null;
  let ctrl = null;
  let seq = 0;

  const cancel = () => {
    clearTimeout(timer);
    timer = null;
    seq += 1;
    if (ctrl) ctrl.abort();
    ctrl = null;
  };

  const run = (body, onResult) => {
    cancel();
    const mine = seq;
    timer = setTimeout(() => {
      timer = null;
      const current = new AbortController();
      ctrl = current;
      api.post("/conditions/try", body, { signal: current.signal }).then(
        (result) => {
          if (mine === seq) onResult({ result });
        },
        (error) => {
          if (mine === seq && !isAbortError(error)) onResult({ error });
        }
      );
    }, delayMs);
  };

  return { run, cancel };
}

const count = (n) => Number(n ?? 0).toLocaleString("en-US");
const rfis = (n) => (Number(n) === 1 ? "1 RFI" : `${count(n)} RFIs`);

/**
 * A Try-it reply in words: {headline, split?, delta?, pending?, examples, errors}. Examples
 * carry the RFI number, title and why (the id is only a list key, never shown).
 */
export function tryItText(result, target) {
  const n = result?.count ?? 0;
  const out = {
    headline:
      target === "received"
        ? `${rfis(n)} would get a different received date`
        : `${rfis(n)} ${Number(n) === 1 ? "matches" : "match"}`,
  };
  if (result?.counts) out.split = `${count(result.counts.items)} included · ${count(result.counts.review)} to review`;
  if (result?.delta) out.delta = `+${count(result.delta.added)} / −${count(result.delta.removed)} vs saved`;
  if (result?.pending) out.pending = `${rfis(result.pending)} ${Number(result.pending) === 1 ? "has" : "have"} no history yet`;
  out.examples = (Array.isArray(result?.examples) ? result.examples : []).slice(0, MAX_EXAMPLES).map((e) => ({
    key: e.id,
    number: e.customIdentifier,
    title: e.title,
    why: e.why,
  }));
  out.errors = Array.isArray(result?.errors) ? result.errors : [];
  return out;
}

export const TRY_IT_FAILED = "Try it didn't work this time — keep editing or try again.";

/**
 * A failed Try-it request in words, as lines: the server's plain-language checks (`errors` /
 * `messages` in the reply body) when it sent them, else the setup wording. Never an id or a
 * code.
 */
export function tryItErrorText(err) {
  const body = err?.body;
  const list = [body?.errors, body?.messages].find((x) => Array.isArray(x) && x.length) ?? [];
  const lines = list.filter((m) => typeof m === "string" && m.trim() && !isOpaqueId(m.trim()));
  return lines.length ? lines : [describeSetupError(err, TRY_IT_FAILED)];
}
