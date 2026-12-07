// Saved views (GET /views JSON): listing shape, picker grouping, Save as rules, the cached
// listing for first paint, the rows URL and the debounced Try-it runner. The RFI page always
// works on saved views, asked by id.

import { AuthError, ForbiddenError, NotFoundError, TimeoutError, isAbortError, unavailableText, viewPath } from "./api.js";
import { conditionLines, emptyCondition, nodeGroup } from "./conditions.js";
import { isOpaqueId } from "./fieldCatalog.js";
import { can, isProjectGoneError } from "./projects.js";
import { describeSetupError } from "./setup.js";
import { DEFAULT_KIND, kindCacheName, kindUi, normalizeKind } from "./itemKinds.js";
import { projectKey } from "./viewCache.js";
import { count, itemsCount, viewQuery } from "./viewGroups.js";

const CACHE_KIND = "views";
const MAX_EXAMPLES = 10;

export const SHARED_REASON = "You can save views for yourself. Sharing needs permission to edit rules.";

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isView = (v) => isObject(v) && typeof v.id === "string" && v.id && typeof v.name === "string";

/** GET /views JSON -> {mode, canCreateShared, views}, or null when the shape is wrong. */
export function normalizeViews(raw) {
  if (!isObject(raw) || typeof raw.mode !== "string" || !Array.isArray(raw.views)) return null;
  const notices = Array.isArray(raw.notices) ? raw.notices.filter((n) => typeof n === "string" && n) : [];
  return { mode: raw.mode, canCreateShared: raw.canCreateShared === true, views: raw.views.filter(isView), notices };
}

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

/** The cached views listing of a project's `kind` (RFIs: today's key; never another kind's). */
export function readCachedViews(projectId, kind = DEFAULT_KIND) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, kindCacheName(CACHE_KIND, kind)));
    return raw ? normalizeViews(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function saveCachedViews(projectId, listing, kind = DEFAULT_KIND) {
  const next = normalizeViews(listing);
  if (!next) return;
  try {
    localStorage.setItem(projectKey(projectId, kindCacheName(CACHE_KIND, kind)), JSON.stringify(next));
  } catch {
    /* storage full or blocked: the in-memory listing still applies */
  }
}

/**
 * Project-relative rows URL of a view, with the search box text, the columns' fields and the
 * group (the default group is left out).
 */
export function viewRowsUrl(id, q, fields, group) {
  return `${viewPath(id)}/rows${viewQuery(q, fields, group)}`;
}

/** The rows URL of a load's args {view, q, fieldKeys, group}: the saved view `view` (its id). */
export const rowsRequestUrl = ({ view, q, fieldKeys, group }) => viewRowsUrl(view, q, fieldKeys, group);

export const VIEWS_LOAD_FAILED = "Couldn't load this project's views.";
export const VIEWS_FROM_EARLIER = "Showing the views from an earlier visit.";

/**
 * The RFI page after GET /views failed: `listing` = the copy it keeps (the cached one, or null;
 * never a made-up empty listing), `error` in words (saying when the kept copy is shown),
 * `projectGone` for a 404 / 403 (the project
 * is archived, removed or no longer visible: the app moves on). A 404 is an error like any
 * other, never "this project has no saved views".
 */
export function viewsLoadFailed(listing, err) {
  const gone = isProjectGoneError(err);
  let error = VIEWS_LOAD_FAILED;
  if (err instanceof TimeoutError) error = "The views are taking too long to load.";
  else if (err instanceof AuthError) error = "Your sign-in has expired — please sign in again.";
  else if (err instanceof ForbiddenError) error = "You don't have access to this project — ask an Admin or your PM.";
  else if (err instanceof NotFoundError) error = "This project is no longer available.";
  else if (err?.status === 0) error = "Can't reach the server.";
  else if (err?.status === 503) error = unavailableText(err);
  if (listing) error = `${error} ${VIEWS_FROM_EARLIER}`;
  return { listing: listing ?? null, error, projectGone: gone };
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


/**
 * A Try-it reply in words: {headline, split?, delta?, pending?, examples, errors}. Examples
 * carry the item number, title and why (the id is only a list key, never shown). `kind`: whose
 * words (RFIs by default).
 */
export function tryItText(result, target, kind = DEFAULT_KIND) {
  const n = result?.count ?? 0;
  const items = (k) => itemsCount(k, kind);
  const out = {
    headline:
      target === "received"
        ? `${items(n)} would get a different received date`
        : `${items(n)} ${Number(n) === 1 ? "matches" : "match"}`,
  };
  if (result?.counts) out.split = `${count(result.counts.items)} included · ${count(result.counts.review)} to review`;
  if (result?.delta) out.delta = `+${count(result.delta.added)} / −${count(result.delta.removed)} vs saved`;
  if (result?.pending) out.pending = `${items(result.pending)} ${Number(result.pending) === 1 ? "has" : "have"} no history yet`;
  out.examples = (Array.isArray(result?.examples) ? result.examples : []).slice(0, MAX_EXAMPLES).map((e) => ({
    key: e.id,
    number: "customIdentifier" in e ? e.customIdentifier : e.number,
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

// ---------------------------------------------------------------------------------------------
// Main page: which view is open, the Filters summary, Save and Save as.

const SELECTED_KIND = "selectedView";
const URL_PARAM = "view";
const MAX_NAME = 120; // same rule as the server's check_catalog_name
export const EMPTY_FILTER_TEXT = "All RFIs in scope";
/** The filter summary of a view without conditions, in the kind's words. */
export const emptyFilterText = (kind = DEFAULT_KIND) => `All ${kindUi(kind).countMany} in scope`;

/**
 * The view to open: the URL's `?view=` when the listing has it, else the one remembered for the
 * project, else the first shared view, else the first of mine; null when there are none.
 */
export function selectedViewFromUrl(listing, search, remembered) {
  const views = Array.isArray(listing?.views) ? listing.views : [];
  const has = (id) => !!id && views.some((v) => v.id === id);
  const fromUrl = new URLSearchParams(search || "").get(URL_PARAM);
  if (has(fromUrl)) return fromUrl;
  if (has(remembered)) return remembered;
  const { shared, mine } = groupViews(views);
  return shared[0]?.id ?? mine[0]?.id ?? null;
}

/** `search` with `?view=` set to `id` (removed for null), other parameters kept. */
export function searchWithView(search, id) {
  const params = new URLSearchParams(search || "");
  if (id) params.set(URL_PARAM, id);
  else params.delete(URL_PARAM);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export function readRememberedView(projectId, kind = DEFAULT_KIND) {
  try {
    return localStorage.getItem(projectKey(projectId, kindCacheName(SELECTED_KIND, kind))) || null;
  } catch {
    return null;
  }
}

export function rememberView(projectId, id, kind = DEFAULT_KIND) {
  try {
    localStorage.setItem(projectKey(projectId, kindCacheName(SELECTED_KIND, kind)), id);
  } catch {
    /* storage blocked: the URL still carries the view */
  }
}

/**
 * The field keys a view's rows are asked with: its enabled columns in `order`. Columns are the
 * increment tab's {key, label, enabled, order, type} shape (the Views tab writes the same).
 */
export function columnKeys(columns) {
  return (Array.isArray(columns) ? columns : [])
    .filter((c) => c && typeof c.key === "string" && c.enabled)
    .slice()
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((c) => c.key);
}

/** The View picker's groups, non-empty only: [{label: "Shared" | "My views", views}]. */
export function pickerGroups(listing) {
  const { shared, mine } = groupViews(listing?.views);
  return [
    { label: "Shared", views: shared },
    { label: "My views", views: mine },
  ].filter((g) => g.views.length);
}

const sameFilter = (a, b) => JSON.stringify(a ?? emptyCondition()) === JSON.stringify(b ?? emptyCondition());

/** Whether an edited filter differs from the view's saved one (no edit = not dirty). */
export const isDraftDirty = (view, draft) => !!draft && !sameFilter(view?.filter, draft);

/**
 * The Filters summary: {lines: [{depth, text, group?}], search, dirty}. Saved filters read the
 * server's `filterSummary`; an edited filter reads by name through the schema (a root "All of"
 * is implied, so its rules read at the top level). `search` is the saved search in words.
 */
export function viewSummary(view, { draft = null, schema = null } = {}) {
  const dirty = isDraftDirty(view, draft);
  let lines;
  if (dirty) {
    lines = conditionLines(draft, schema, EMPTY_FILTER_TEXT);
    if (lines[0]?.group && nodeGroup(draft?.root)?.op === "all" && !draft.root.label) {
      lines = lines.slice(1).map((l) => ({ ...l, depth: l.depth - 1 }));
    }
  } else {
    const saved = typeof view?.filterSummary === "string" ? view.filterSummary.trim() : "";
    lines = [{ depth: 0, text: saved || EMPTY_FILTER_TEXT }];
  }
  const query = typeof view?.query === "string" ? view.query.trim() : "";
  return { lines, search: query ? `Saved search: ${query}` : null, dirty };
}

const foldName = (s) => String(s ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();

/** Names a new view must not repeat: shared views, or my own private ones. */
const namesIn = (views, visibility) =>
  new Set(
    (Array.isArray(views) ? views : [])
      .filter((v) => (visibility === "shared" ? v.visibility === "shared" : v.visibility === "private" && v.mine))
      .map((v) => foldName(v.name))
  );

/** Save as's suggested name: "{name} copy" (then "copy 2", …), free among every listed view. */
export function defaultSaveAsName(view, views) {
  const base = typeof view?.name === "string" ? view.name.trim() : "";
  if (!base) return "New view";
  const taken = new Set((Array.isArray(views) ? views : []).map((v) => foldName(v.name)));
  for (let n = 1; ; n += 1) {
    const suffix = n === 1 ? " copy" : ` copy ${n}`;
    const name = `${base.slice(0, MAX_NAME - suffix.length).trim()}${suffix}`;
    if (!taken.has(foldName(name))) return name;
  }
}

/** What is wrong with a Save as name (null = nothing): length, then the duplicate rule. */
export function saveAsNameError(name, visibility, views) {
  const trimmed = String(name ?? "").trim();
  if (!trimmed) return "Give the view a name.";
  if (trimmed.length > MAX_NAME) return `Keep the name to ${MAX_NAME} characters or fewer.`;
  if (namesIn(views, visibility).has(foldName(trimmed))) {
    return visibility === "shared" ? "A shared view already has this name." : "You already have a view with this name.";
  }
  return null;
}

/** PUT /views/{id} body for Save: the edited filter at the version it was edited from. */
export const saveViewBody = (view, draft) => ({ version: view.version, filter: draft });

/** POST /views body for Save as: the filter (or its edit), saved search and columns of `view`. */
export function saveAsBody(view, draft, { name, visibility, copyInternalColumns = false, kind = DEFAULT_KIND }) {
  const k = normalizeKind(kind);
  const body = {
    name: String(name ?? "").trim(),
    visibility,
    filter: draft ?? view?.filter ?? emptyCondition(k),
    query: typeof view?.query === "string" ? view.query : "",
    columns: Array.isArray(view?.columns) ? view.columns : [],
  };
  if (view?.id) body.fromViewId = view.id;
  if (k !== DEFAULT_KIND) body.kind = k; // RFIs: today's body (the server's default kind)
  // fresh, empty copies of the source view's own NYA columns (a shared copy only)
  if (view?.id && copyInternalColumns && visibility === "shared") body.copyInternalColumns = true;
  return body;
}

/** The listing with `view` replacing the one with its id, or added at the end. */
export function withView(listing, view) {
  if (!listing || !isView(view)) return listing ?? null;
  const i = listing.views.findIndex((v) => v.id === view.id);
  const views = i === -1 ? [...listing.views, view] : listing.views.map((v, j) => (j === i ? view : v));
  return { ...listing, views };
}

export const STALE_VIEW_TEXT =
  "Someone else changed this view since you opened it. Your edits are kept — check them and save again.";
export const SAVE_VIEW_FAILED = "Couldn't save the view — please try again.";
const SAVE_CODES = {
  duplicate_name: "A view with this name already exists — pick another name.",
  too_many_private_views: "You already have 50 views of your own — delete one to save another.",
  stale_view: STALE_VIEW_TEXT,
  foreign_internal_column: "The columns include another view's NYA column. Take it off the view, then save.",
  unknown_internal_column: "The columns include an NYA column that no longer exists. Take it off the view, then save.",
  view_not_shared: "Only shared views can have their own NYA columns: untick copying them, or save the view for everyone.",
};

/** A failed Save / Save as in words, as lines; the server's checks when it sent them. */
export function saveViewErrorText(err) {
  const code = err?.body?.error;
  if (code && SAVE_CODES[code]) return [SAVE_CODES[code]];
  if (code === "invalid_condition") {
    const msgs = Array.isArray(err.body.messages) ? err.body.messages : [];
    const lines = msgs.filter((m) => typeof m === "string" && m.trim() && !isOpaqueId(m.trim()));
    return lines.length ? lines : ["These filters can't be saved — check them and try again."];
  }
  if (err?.status === 404) return ["This view is no longer available."];
  return [describeSetupError(err, SAVE_VIEW_FAILED)];
}

/** The table's empty text for a view. */
export function viewEmptyMessage({ hasReview, reviewCount = 0, q = "", kind = DEFAULT_KIND }) {
  const items = kindUi(kind).countMany;
  if (hasReview) return reviewCount ? `No ${items} included yet. Check Needs review above.` : `No ${items} in this view yet.`;
  return q ? `No ${items} match this search. Try fewer words, or OR between alternatives.` : `No ${items} match this view's filters.`;
}

/** A failed rows load in words, by the view's name (never its id). */
export function viewLoadError(err, name) {
  if (!err) return "";
  if (err instanceof TimeoutError) return `${name || "This view"} is taking too long to load.`;
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  if (err instanceof ForbiddenError) return "You don't have access to this project — ask an Admin or your PM.";
  if (err instanceof NotFoundError) return "This view is no longer available.";
  if (err.status === 0) return "Can't reach the server.";
  if (err.status === 503) return unavailableText(err);
  return name ? `Couldn't load ${name}.` : "Couldn't load this view.";
}
