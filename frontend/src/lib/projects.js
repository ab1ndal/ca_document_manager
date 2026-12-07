// Project selection and permissions. The URL carries the selected project (`?project=`) so
// links are shareable; the last choice is remembered in localStorage. The server checks every
// request; `can` only decides what the UI shows.

import { ForbiddenError, NotFoundError } from "./api.js";

const LAST_PROJECT_KEY = "cadm:lastProject";

const isVisible = (projects, id) => !!id && projects.some((p) => p.id === id);

/**
 * The URL's project if visible to the user, else the remembered one, else the first active one
 * (Admins also see setup and archived projects), else the first; null when none.
 */
export function pickProjectId(projects, urlId, storedId) {
  if (!Array.isArray(projects) || projects.length === 0) return null;
  if (isVisible(projects, urlId)) return urlId;
  if (isVisible(projects, storedId)) return storedId;
  return (projects.find((p) => p.status === "active") ?? projects[0]).id;
}

/**
 * A 404/403 on a project route: the project was removed or archived, or the user's access was
 * revoked (the UI only asks for views and project data the server always knows).
 */
export function isProjectGoneError(err) {
  return err instanceof NotFoundError || err instanceof ForbiddenError;
}

/** After reloading the project list: keep `currentId` if still visible, else pick another. */
export function reconcileProject(projects, currentId) {
  if (isVisible(projects || [], currentId)) return { projectId: currentId, gone: false };
  return { projectId: pickProjectId(projects, null, null), gone: true };
}

/** Whether the project's permissions (from /api/projects) include `action`. */
export function can(project, action) {
  return Array.isArray(project?.permissions) && project.permissions.includes(action);
}

export function readLocation() {
  const params = new URLSearchParams(window.location.search);
  return { projectId: params.get("project") || null, page: params.get("page") || null };
}

/** Put the project (and page, when given) in the URL without adding a history entry. */
export function writeLocation({ projectId, page }) {
  const url = new URL(window.location.href);
  if (projectId) url.searchParams.set("project", projectId);
  else url.searchParams.delete("project");
  if (page) url.searchParams.set("page", page);
  else url.searchParams.delete("page");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

export function readLastProject() {
  try {
    return localStorage.getItem(LAST_PROJECT_KEY) || null;
  } catch {
    return null;
  }
}

export function saveLastProject(projectId) {
  try {
    localStorage.setItem(LAST_PROJECT_KEY, projectId);
  } catch {
    /* storage blocked: the URL still carries the project */
  }
}

/** Words for a person marked "Left NYA" on the NYA list (every API call answers 403 `left_company`). */
export const LEFT_COMPANY_TEXT = "Your NYA account no longer has access to this app. Ask an Admin if this is wrong.";

/** Whether `err` is the API's refusal of a person marked "Left NYA". */
export const isLeftCompany = (err) => err?.status === 403 && err?.body?.error === "left_company";
