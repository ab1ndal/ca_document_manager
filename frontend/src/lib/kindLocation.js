// Which document kind a project page shows (RFIs, or Submittals when the project has them on):
// the URL's `?kind=` (shareable), else the kind this user last opened in this project
// (localStorage under `projectKey(pid, "itemKind")`, so it is per signed-in user and purged with
// the other caches on sign-out), else RFIs. RFI URLs carry no `?kind=`, as before submittals.

import { DEFAULT_KIND, KIND_UI, kindUi, normalizeKind } from "./itemKinds.js";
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

/** The kinds a project has switched on (the project JSON's `itemKinds`); RFIs always. */
export function enabledKinds(project) {
  const list = Array.isArray(project?.itemKinds) ? project.itemKinds.filter(isKnown) : [];
  return list.includes(DEFAULT_KIND) ? list : [DEFAULT_KIND, ...list];
}

/**
 * The kind to show: the requested one when known and switched on, else the remembered one when
 * switched on, else RFIs. `refused` = the requested kind when it is known but not switched on
 * (an old link: the page says so), "unknown" for a value that is no kind, else null; either
 * way the URL's `?kind=` is to be removed.
 */
export function resolveKind({ requested = null, remembered = null, enabled = [DEFAULT_KIND] } = {}) {
  const on = (k) => isKnown(k) && (k === DEFAULT_KIND || enabled.includes(k));
  if (requested !== null && requested !== undefined) {
    if (on(requested)) return { kind: requested, refused: null };
    return { kind: on(remembered) ? remembered : DEFAULT_KIND, refused: isKnown(requested) ? requested : "unknown" };
  }
  return { kind: on(remembered) ? remembered : DEFAULT_KIND, refused: null };
}

/** Whether choosing between `requested` and `remembered` needs the project's enabled kinds. */
export const needsEnabledKinds = (requested, remembered) =>
  (requested != null && requested !== DEFAULT_KIND) || (requested == null && isKnown(remembered) && remembered !== DEFAULT_KIND);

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
 * The kinds the header switch offers: RFIs plus every switched-on kind whose first full read is
 * done (`kinds.<kind>.detailCompleteAt` in the project detail; a run ending with warnings
 * counts), plus `current` (the kind shown) when switched on, so a page of another kind whose
 * first read still runs (or whose detail has no `kinds` entry yet) always has the way back to
 * RFIs. Fewer than two: no switch.
 */
export function switchKinds(project, current = DEFAULT_KIND) {
  const kinds = project?.kinds && typeof project.kinds === "object" ? project.kinds : {};
  return enabledKinds(project).filter(
    (k) => k === DEFAULT_KIND || k === current || !!kinds[k]?.detailCompleteAt
  );
}

/** A kind's first read state from the project detail: {reading, sourceName}. */
export function firstReadState(project, kind) {
  if (normalizeKind(kind) === DEFAULT_KIND) return { reading: false, sourceName: null };
  const k = project?.kinds?.[kind];
  return { reading: !k?.detailCompleteAt, sourceName: k?.sourceName || null };
}
