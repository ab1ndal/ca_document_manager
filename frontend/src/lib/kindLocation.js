// Which document kind a project page shows (each kind can be turned off; at least one is on):
// the URL's `?kind=` (shareable), else the kind this user last opened in this project
// (localStorage under `projectKey(pid, "itemKind")`, so it is per signed-in user and purged with
// the other caches on sign-out), else the project's landing kind (its first enabled kind: RFIs
// when on). RFI URLs carry no `?kind=`, as before submittals.

import { ALL_KINDS, DEFAULT_KIND, KIND_UI, kindUi, normalizeKind } from "./itemKinds.js";
import { projectKey } from "./viewCache.js";

export const KIND_PARAM = "kind";
const REMEMBER = "itemKind";
// URL parameters that belong to one kind's page: dropped on a switch (view ids differ per kind,
// the group resets to "With NYA now", an open item's number belongs to its own kind).
const PAGE_PARAMS = ["show", "view", "rfi", "submittal", "edit"];

const isKnown = (kind) => typeof kind === "string" && Object.hasOwn(KIND_UI, kind);

/**
 * The kind the URL asks for, or null: `?kind=` when present (any value; checked later), else
 * RFIs for an `?rfi=` link (RFI links carry no `?kind=`, so a remembered kind never hides the
 * RFI it opens), else `?submittal=` (an old submittal link). With both item params the
 * `?kind=` decides, and without it RFIs.
 */
export function requestedKind(search) {
  const params = new URLSearchParams(search || "");
  const asked = params.get(KIND_PARAM);
  if (asked !== null) return asked;
  if (params.get(KIND_UI.rfi.urlParam)) return DEFAULT_KIND;
  const submittal = KIND_UI.submittal.urlParam;
  if (params.get(submittal)) return submittal;
  return null;
}

/**
 * The kinds a project has switched on (the project JSON's `itemKinds`), in the app's order.
 * Any kind can be off (RFIs too); a project without a readable list (an older server, the
 * list entry before the detail loads) has RFIs, as the server says for a project never set.
 */
export function enabledKinds(project) {
  const stored = Array.isArray(project?.itemKinds) ? project.itemKinds : [];
  const list = ALL_KINDS.filter((k) => stored.includes(k));
  return list.length ? list : [DEFAULT_KIND];
}

/** The kind a project opens on: its first enabled kind (RFIs when on). */
export const landingKind = (project) => enabledKinds(project)[0];

/**
 * The kind to show: the requested one when known and switched on, else the remembered one when
 * switched on, else the landing kind (the first of `enabled`). `refused` = the requested kind
 * when it is known but not switched on (an old link: the page says so), "unknown" for a value
 * that is no kind, else null; either way the URL's `?kind=` is to be removed.
 */
export function resolveKind({ requested = null, remembered = null, enabled = [DEFAULT_KIND] } = {}) {
  const kinds = Array.isArray(enabled) && enabled.some(isKnown) ? enabled.filter(isKnown) : [DEFAULT_KIND];
  const on = (k) => isKnown(k) && kinds.includes(k);
  const fallback = on(remembered) ? remembered : kinds[0];
  if (requested !== null && requested !== undefined) {
    if (on(requested)) return { kind: requested, refused: null };
    return { kind: fallback, refused: isKnown(requested) ? requested : "unknown" };
  }
  return { kind: fallback, refused: null };
}

/** Whether `project` (a list entry or the detail) carries its enabled kinds (`itemKinds`). */
export const knowsKinds = (project) =>
  Array.isArray(project?.itemKinds) && project.itemKinds.some(isKnown);

/**
 * Whether choosing the kind needs the project's enabled kinds from its detail: never when
 * `project` (the list entry) already carries them (`itemKinds`, newer servers); else a non-RFI
 * kind asked or remembered, or nothing at all (a first visit: the landing kind depends on the
 * project). RFIs asked (an `?rfi=` link) or remembered show at once; when RFIs turned out to be
 * off, the page moves to the landing kind once the detail says so.
 */
export const needsEnabledKinds = (requested, remembered, project = null) => {
  if (knowsKinds(project)) return false;
  return requested != null ? requested !== DEFAULT_KIND : remembered !== DEFAULT_KIND;
};

/** The toast for an old link to a kind the project has not switched on. */
export const kindOffText = (kind) =>
  `${kindUi(kind).nounPlural} aren't turned on for this project. An Admin can turn them on in Project setup.`;

export function readRememberedKind(projectId) {
  try {
    const k = localStorage.getItem(projectKey(projectId, REMEMBER));
    return isKnown(k) ? k : null;
  } catch {
    return null;
  }
}

export function rememberKind(projectId, kind) {
  try {
    localStorage.setItem(projectKey(projectId, REMEMBER), normalizeKind(kind));
  } catch {
    /* storage blocked: the URL still carries the kind */
  }
}

/** `search` with `?kind=` set (RFIs: removed), other parameters kept. */
export function searchWithKind(search, kind) {
  const params = new URLSearchParams(search || "");
  const k = normalizeKind(kind);
  if (k === DEFAULT_KIND) params.delete(KIND_PARAM);
  else params.set(KIND_PARAM, k);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

/** `search` after switching to `kind`: the kind set, the old kind's page parameters dropped. */
export function searchForKindSwitch(search, kind) {
  const params = new URLSearchParams(search || "");
  for (const p of PAGE_PARAMS) params.delete(p);
  return searchWithKind(params.toString(), kind);
}

/** The switch's link to `kind` in a project: shareable, opens in a new tab (always names the kind). */
export function kindHref(projectId, kind) {
  const params = new URLSearchParams();
  if (projectId) params.set("project", projectId);
  params.set(KIND_PARAM, normalizeKind(kind));
  return `?${params.toString()}`;
}

/** Write `kind` to the address bar (no history entry); `switching` also drops the page params. */
export function writeKindToUrl(kind, { switching = false } = {}) {
  const { pathname, search, hash } = window.location;
  const next = switching ? searchForKindSwitch(search, kind) : searchWithKind(search, kind);
  window.history.replaceState(window.history.state, "", `${pathname}${next}${hash}`);
}

/**
 * The kinds the header switch offers: the landing kind plus every switched-on kind whose first
 * full read is done (`kinds.<kind>.detailCompleteAt` in the project detail; a run ending with
 * warnings counts), plus `current` (the kind shown) when switched on, so a page of another kind
 * whose first read still runs (or whose detail has no `kinds` entry yet) always has the way back
 * to the landing kind. Fewer than two (e.g. a project with Submittals only): no switch.
 */
export function switchKinds(project, current = null) {
  const kinds = project?.kinds && typeof project.kinds === "object" ? project.kinds : {};
  const landing = landingKind(project);
  return enabledKinds(project).filter(
    (k) => k === landing || k === current || !!kinds[k]?.detailCompleteAt
  );
}

/** A kind's first read state from the project detail: {reading, sourceName}. */
export function firstReadState(project, kind) {
  if (normalizeKind(kind) === DEFAULT_KIND) return { reading: false, sourceName: null };
  const k = project?.kinds?.[kind];
  return { reading: !k?.detailCompleteAt, sourceName: k?.sourceName || null };
}
