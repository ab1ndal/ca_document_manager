import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { InteractionRequiredAuthError, InteractionStatus } from "@azure/msal-browser";
import { useIsAuthenticated, useMsal } from "@azure/msal-react";
import LoginPage from "./pages/LoginPage";
import ProjectPickerPage from "./pages/ProjectPickerPage";
// Loaded on demand: the RFI page never needs the highlights editor.
const HighlightsPage = React.lazy(() => import("./pages/HighlightsPage"));
// The project pages (and AG Grid with them) load as their own chunks. The main page's chunk starts
// downloading as soon as the workspace mounts, alongside /api/me, so opening a project rarely waits.
const loadMainPage = () => import("./pages/MainPage");
const MainPage = React.lazy(loadMainPage);
const ProjectSetupPage = React.lazy(() => import("./pages/ProjectSetupPage"));
// Firm page (Admins, Principals): its own chunk, never in the RFI page bundle.
const AdminPage = React.lazy(() => import("./pages/AdminPage"));
// Response dashboard (every member): its own chunk.
const DashboardPage = React.lazy(() => import("./pages/DashboardPage"));
import NewProjectDialog from "./components/setup/NewProjectDialog";
import { Button } from "./components/ui/button";
import { apiScopes } from "./lib/authConfig";
import { initTelemetry, setTelemetryContext } from "./lib/telemetry";
import { AuthError, TimeoutError, createApi, unavailableText } from "./lib/api";
import { clearAllCaches, setCacheUser } from "./lib/viewCache";
import { afterRecheck, startNotice, startProjectId, takeFreshSignIn } from "./lib/projectPicker";
import { writeRfiParam } from "./lib/findRfi";
import { writeItemParam } from "./lib/findItem";
import { clearDashboardParams } from "./lib/dashboard";
import { ItemKindProvider } from "./hooks/useItemKind";
import { DEFAULT_KIND, SUBMITTAL } from "./lib/itemKinds";
import {
  enabledKinds,
  kindOffText,
  knowsKinds,
  needsEnabledKinds,
  readRememberedKind,
  rememberKind,
  requestedKind,
  resolveKind,
  writeKindToUrl,
} from "./lib/kindLocation";
import {
  LEFT_COMPANY_TEXT,
  can,
  isLeftCompany,
  isProjectGoneError,
  readLastProject,
  readLocation,
  reconcileProject,
  saveLastProject,
  writeLocation,
} from "./lib/projects";

const LOAD_TIMEOUT_MS = 8000;

const SETUP_PAGE = "setup";
const HIGHLIGHTS_PAGE = "highlights"; // every project member (view); editing needs edit_rules
const ADMIN_PAGE = "admin"; // firm Admins and Principals, with or without a selected project
const OPS_PAGE = "ops"; // a stale link: lands on the admin page's Server tab
const DASHBOARD_PAGE = "dashboard"; // every project member (view)
const PAGES = [SETUP_PAGE, HIGHLIGHTS_PAGE, ADMIN_PAGE, DASHBOARD_PAGE];

// The admin page's own URL params (tab, activity filters): dropped once the page is left.
const ADMIN_PARAMS = ["tab", "logProject", "action", "by", "from", "to", "view", "who"];
function clearAdminLocation() {
  const url = new URL(window.location.href);
  if (!ADMIN_PARAMS.some((k) => url.searchParams.has(k))) return;
  for (const k of ADMIN_PARAMS) url.searchParams.delete(k);
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

// "Open in the NYA list" (project setup, Admins): the admin page's People tab, searching for the
// person (`who` = their name; read once by the page, never an id). Mirrors lib/admin's
// writePeopleLink without pulling the admin chunk into this bundle.
function writePeopleLink(who = "") {
  const url = new URL(window.location.href);
  for (const k of ADMIN_PARAMS) url.searchParams.delete(k);
  url.searchParams.set("tab", "people");
  if (who) url.searchParams.set("who", who.slice(0, 100));
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

// "See recent syncs" (project setup's sync status, Admins): the admin page's Server tab, whose
// "Recent syncs" lists every project's runs.
function writeServerTabLink() {
  const url = new URL(window.location.href);
  for (const k of ADMIN_PARAMS) url.searchParams.delete(k);
  url.searchParams.set("tab", "server");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

function initialPage() {
  const { page } = readLocation();
  if (page === OPS_PAGE) return ADMIN_PAGE;
  return PAGES.includes(page) ? page : null;
}
const canOpenSetup = (project) => can(project, "manage_members");

const PROJECT_GONE_NOTICE = { message: "This project is no longer available.", kind: "warning" };

const ACC_NOTICES = {
  connected: { message: "ACC connected. A sync will bring the data up to date.", kind: "success" },
  denied: { message: "ACC connection was cancelled.", kind: "warning" },
  error: { message: "ACC connection failed — please try again.", kind: "error" },
};

// One-shot notice from the ACC OAuth callback (`?acc=connected|denied|error`).
function readAccNotice() {
  const value = new URLSearchParams(window.location.search).get("acc");
  return value ? ACC_NOTICES[value] ?? null : null;
}

function describeProjectsError(err) {
  if (isLeftCompany(err)) return LEFT_COMPANY_TEXT;
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  if (err instanceof TimeoutError) return "The server is taking too long to answer.";
  if (err?.status === 0) return "Can't reach the server.";
  if (err?.status === 503) return unavailableText(err);
  return "Couldn't load your projects.";
}

function CenteredStatus({ children }) {
  return (
    <div className="flex min-h-screen w-full flex-col items-center justify-center gap-4 bg-nya-ground px-6 text-center">
      {children}
    </div>
  );
}

export function Spinner({ label }) {
  return (
    <CenteredStatus>
      <div className="h-10 w-10 animate-spin rounded-full border-4 border-nya-rule border-t-nya-ink motion-reduce:animate-none" aria-hidden="true" />
      <p className="text-sm text-slate-600" role="status">{label}</p>
    </CenteredStatus>
  );
}

// Fallback while a page's code chunk downloads (usually well under a second): the page ground and
// a quiet line, no spinner.
function PageLoading() {
  return (
    <CenteredStatus>
      <p className="text-sm text-slate-600" role="status">Opening the project…</p>
    </CenteredStatus>
  );
}

/**
 * Signed in: loads /api/me and the visible projects once, keeps the selected project in the URL
 * (`?project=`) and localStorage, and renders that project's page. With no project selected -
 * right after a fresh sign-in (unless the URL names a visible project), from the header's "All
 * projects", or when the user has none - it shows the "Choose a project" page. The selected project's
 * detail (connection, sync) loads in the background; the list entry already carries the
 * permissions, so the page never waits for it. A 404/403 on the selected project (archived,
 * removed, access revoked) reloads the list and moves to another project.
 */
export function Workspace({ api, onLogout }) {
  useEffect(() => {
    // Warm-up only: a failed download surfaces when the page renders (error boundary, Reload).
    loadMainPage().catch(() => {});
  }, []);
  const [me, setMe] = useState(null);
  const [projects, setProjects] = useState(null); // null = loading
  const [loadError, setLoadError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [projectId, setProjectId] = useState(null);
  const [detail, setDetail] = useState(null); // {id, data}
  const [detailFailed, setDetailFailed] = useState(null); // project id whose detail failed to load
  const [detailAttempt, setDetailAttempt] = useState(0);
  const [notice, setNotice] = useState(readAccNotice); // one-shot toast for the next page
  // `?page=setup` opens project setup (only for projects the user may manage), `?page=highlights`
  // the highlight rules
  const [page, setPage] = useState(initialPage);
  const [adminTab] = useState(() => (readLocation().page === OPS_PAGE ? "server" : null));
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  // One-shot: the setup page's "Edit views" opens the RFI page with the views editor.
  const [initialEdit, setInitialEdit] = useState(null);
  // One-shot: the view open on the RFI page when "Dashboard" was chosen (preselected scope).
  const [dashboardScope, setDashboardScope] = useState(null);
  const projectIdRef = useRef(projectId);
  useEffect(() => {
    projectIdRef.current = projectId;
  }, [projectId]);
  // The document kind asked for by the URL (`?kind=`, or an old `?submittal=` link) or by the
  // header switch; null = the kind remembered for the project, else RFIs. Cleared on a project
  // switch (a kind belongs to the project it was chosen in).
  const [kindAsked, setKindAsked] = useState(() => requestedKind(window.location.search));

  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.has("acc")) {
      url.searchParams.delete("acc");
      window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const opts = { timeoutMs: LOAD_TIMEOUT_MS };
    Promise.all([api.get("/api/me", opts).catch(() => null), api.get("/api/projects", opts)])
      .then(([who, res]) => {
        if (cancelled) return;
        const list = Array.isArray(res?.projects) ? res.projects : [];
        setMe(who);
        setProjects(list);
        // taken here, after the cancel check: StrictMode's first (cancelled) run must not eat it
        const start = { urlId: readLocation().projectId, storedId: readLastProject(), freshSignIn: takeFreshSignIn() };
        setProjectId(startProjectId(list, start));
        const linkNotice = startNotice(list, start);
        if (linkNotice) setNotice(linkNotice);
      })
      .catch((err) => {
        if (!cancelled) setLoadError(err);
      });
    return () => {
      cancelled = true;
    };
  }, [api, attempt]);

  // The project `goneId` answered 404/403: reload the visible projects and, if it is no longer
  // among them, switch to another (or the no-projects page). Network failures change nothing.
  const recheckingRef = useRef(false);
  const recheckProjects = useCallback(
    (goneId) => {
      if (recheckingRef.current) return;
      recheckingRef.current = true;
      api
        .get("/api/projects", { timeoutMs: LOAD_TIMEOUT_MS })
        .then((res) => {
          const list = Array.isArray(res?.projects) ? res.projects : [];
          const current = projectIdRef.current;
          // on the picker (no project selected) the list refreshes but nothing moves
          const next = afterRecheck(list, current);
          setProjects(list);
          if (next.gone) {
            setNotice(current === goneId ? PROJECT_GONE_NOTICE : null);
            setProjectId(next.projectId);
          }
        })
        .catch(() => {})
        .finally(() => {
          recheckingRef.current = false;
        });
    },
    [api]
  );

  useEffect(() => {
    if (!projectId) return undefined;
    saveLastProject(projectId);
    let cancelled = false;
    api
      .forProject(projectId)
      .get("", { timeoutMs: LOAD_TIMEOUT_MS })
      .then((data) => {
        if (cancelled) return;
        setDetail({ id: projectId, data });
        setDetailFailed(null);
      })
      .catch((err) => {
        if (cancelled) return;
        if (isProjectGoneError(err)) recheckProjects(projectId);
        // the RFI pages work from the list entry; setup shows the failure and offers a retry
        else setDetailFailed(projectId);
      });
    return () => {
      cancelled = true;
    };
  }, [api, projectId, recheckProjects, detailAttempt]);

  const retryDetail = useCallback(() => {
    setDetailFailed(null);
    setDetailAttempt((n) => n + 1);
  }, []);

  const project = useMemo(() => {
    const entry = projects?.find((p) => p.id === projectId);
    if (!entry) return null;
    return detail?.id === projectId ? { ...entry, ...detail.data } : entry;
  }, [projects, projectId, detail]);

  const onSetupPage = page === SETUP_PAGE && canOpenSetup(project);
  const onHighlightsPage = page === HIGHLIGHTS_PAGE && !!project;
  const onDashboardPage = page === DASHBOARD_PAGE && can(project, "view");
  const isFirm = !!(me?.isAdmin || me?.isPrincipal);
  const onAdminPage = page === ADMIN_PAGE && isFirm;
  // not a firm role (or `me` unreadable): back to the project page
  if (page === ADMIN_PAGE && projects !== null && !isFirm) setPage(null);
  // lost the right to manage this project (own role changed, list reloaded): leave setup for
  // good, so it doesn't reopen if the permission comes back later
  if (page === SETUP_PAGE && project && !onSetupPage) setPage(null);
  const detailState =
    detail?.id === projectId ? "ready" : detailFailed === projectId ? "error" : "loading";

  // The kind shown: a list entry carrying `itemKinds` (newer servers) decides at once; else RFIs
  // asked or remembered never wait, and another kind (asked or remembered), or none (a first
  // visit: the landing kind is the project's first enabled kind) waits for the project's
  // detail, which says which kinds are on. RFIs turned off: the page moves to the landing kind
  // once the kinds are known. A detail that failed to load (with a list without kinds) shows
  // RFIs (nothing is refused: the kinds are unknown).
  const rememberedKind = projectId ? readRememberedKind(projectId) : null;
  const kindPending =
    !!project && detailState === "loading" && needsEnabledKinds(kindAsked, rememberedKind, project);
  const kindsKnown = detailState === "ready" || knowsKinds(project);
  const kindChoice = useMemo(() => {
    if (!kindsKnown) return { kind: DEFAULT_KIND, refused: null };
    return resolveKind({ requested: kindAsked, remembered: rememberedKind, enabled: enabledKinds(project) });
  }, [kindsKnown, kindAsked, rememberedKind, project]);
  // A refused kind's URL clean-up, due (written by the effect below, never during render); the
  // page waits for it, so nothing mounts reading the refused kind's parameters.
  const [kindUrlFix, setKindUrlFix] = useState(null);
  const kind = kindPending || kindUrlFix ? null : kindChoice.kind;
  // an old link to a kind that is off: said once (the page's first toast); the ask is dropped,
  // and so are the refused kind's page parameters (its view, group, `?rfi=` / `?submittal=`)
  if (kindChoice.refused && kindAsked !== null) {
    setKindAsked(null);
    if (kindChoice.refused !== "unknown") {
      setNotice({ message: kindOffText(kindChoice.refused), kind: "warning" });
      setKindUrlFix(kindChoice.kind);
    }
  }
  useEffect(() => {
    if (!kindUrlFix) return;
    writeKindToUrl(kindUrlFix, { switching: true });
    // the URL is clean now: the page may render (one extra render, once per refused link)
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setKindUrlFix(null);
  }, [kindUrlFix]);
  useEffect(() => {
    if (!projectId || !kind) return;
    if (detailState === "ready") rememberKind(projectId, kind);
    writeKindToUrl(kind); // RFIs: no ?kind=; an unknown / refused one leaves the URL
  }, [projectId, kind, detailState]);
  // The header switch (and setup's "Edit views" of a kind): the new kind's page from its
  // remembered view, group reset; the old kind's view / group / item links leave the URL.
  const switchKind = useCallback((next) => {
    writeKindToUrl(next, { switching: true });
    setKindAsked(next);
  }, []);

  const listLoaded = projects !== null;
  useEffect(() => {
    initTelemetry({ post: api.postNoContent, build: __BUILD_ID__ });
  }, [api]);
  const telemetryPage = onAdminPage ? ADMIN_PAGE : onSetupPage ? SETUP_PAGE : onHighlightsPage ? HIGHLIGHTS_PAGE : onDashboardPage ? DASHBOARD_PAGE : "main";
  useEffect(() => {
    setTelemetryContext({ page: telemetryPage, projectId });
  }, [telemetryPage, projectId]);
  useEffect(() => {
    const shown = onAdminPage ? ADMIN_PAGE : onSetupPage ? SETUP_PAGE : onHighlightsPage ? HIGHLIGHTS_PAGE : onDashboardPage ? DASHBOARD_PAGE : null;
    if (!onAdminPage && listLoaded) clearAdminLocation(); // the portal's tab / filters
    if (!onDashboardPage && listLoaded) clearDashboardParams(); // the dashboard's scope / weeks
    if (projectId || onAdminPage) writeLocation({ projectId, page: shown });
    else if (listLoaded) writeLocation({ projectId: null, page: null }); // the picker
  }, [projectId, onSetupPage, onHighlightsPage, onAdminPage, onDashboardPage, listLoaded]);

  const selectProject = useCallback(
    (id) => {
      setNotice(null); // a pending notice belongs to the project it was raised for
      writeRfiParam(""); // an ?rfi= link belongs to the project it was opened in
      writeItemParam("", SUBMITTAL); // and so does a ?submittal= link
      if (id !== projectIdRef.current) {
        setKindAsked(null); // the new project opens on its remembered kind
        writeKindToUrl(DEFAULT_KIND, { switching: true });
      }
      setProjectId(id);
      // setup stays open across projects the user may manage, else back to the RFIs; highlights
      // stays open (every member may see them)
      setPage((current) =>
        current === SETUP_PAGE && !canOpenSetup(projects?.find((p) => p.id === id)) ? null : current
      );
    },
    [projects]
  );

  /**
   * Re-read the visible projects and the current project's detail after a setup change (name,
   * status, connection, platform project, own role). Resolves to the fresh detail, or null.
   */
  const refreshProject = useCallback(async () => {
    const id = projectIdRef.current;
    if (!id) return null;
    const opts = { timeoutMs: LOAD_TIMEOUT_MS };
    const [res, data] = await Promise.all([
      api.get("/api/projects", opts).catch(() => null),
      api.forProject(id).get("", opts).catch(() => null),
    ]);
    if (Array.isArray(res?.projects)) {
      const next = reconcileProject(res.projects, projectIdRef.current);
      setProjects(res.projects);
      if (next.gone) {
        setNotice(PROJECT_GONE_NOTICE);
        setProjectId(next.projectId);
        return null;
      }
    }
    if (data && projectIdRef.current === id) setDetail({ id, data });
    return data;
  }, [api]);

  // A new project (from the New project dialog) opens on its setup page.
  const openCreatedProject = useCallback(
    async (created) => {
      const res = await api.get("/api/projects", { timeoutMs: LOAD_TIMEOUT_MS }).catch(() => null);
      setProjects((list) => {
        if (Array.isArray(res?.projects)) return res.projects;
        // list unavailable: show it until the next reload; its detail brings the permissions
        return [...(list || []).filter((p) => p.id !== created.id), { ...created, permissions: [] }];
      });
      // loud: the server could not create the starter "All RFIs" view (setup offers it again)
      const failed = Array.isArray(created?.notices) ? created.notices.find((n) => typeof n === "string" && n) : null;
      setNotice(failed ? { message: failed, kind: "warning" } : null);
      setProjectId(created.id);
      setPage(SETUP_PAGE);
    },
    [api]
  );

  const openNewProject = useCallback(() => setNewProjectOpen(true), []);
  const showProjects = useCallback(() => {
    setNotice(null);
    setPage(null);
    setProjectId(null);
  }, []);
  const showPage = useCallback((next) => {
    setNotice(null); // a notice is shown once, on the page it was raised for
    setPage(next);
  }, []);
  // `viewsKind`: the kind whose views setup's "Edit views" opens (default: the page's).
  const editViews = useCallback(
    (viewsKind) => {
      if (typeof viewsKind === "string" && viewsKind !== kind) switchKind(viewsKind);
      setInitialEdit("views");
      showPage(null);
    },
    [showPage, switchKind, kind]
  );
  const initialEditDone = useCallback(() => setInitialEdit(null), []);
  const openDashboard = useCallback(
    (viewId) => {
      setDashboardScope(viewId || null);
      showPage(DASHBOARD_PAGE);
    },
    [showPage]
  );

  if (loadError) {
    return (
      <CenteredStatus>
        <p className="text-base font-medium text-slate-800" role="alert">{describeProjectsError(loadError)}</p>
        <div className="flex gap-3">
          {isLeftCompany(loadError) ? null : (
            <Button
              onClick={() => {
                setLoadError(null);
                setAttempt((n) => n + 1);
              }}
            >
              Try again
            </Button>
          )}
          <Button variant="outline" onClick={onLogout}>Sign out</Button>
        </div>
      </CenteredStatus>
    );
  }
  if (projects === null) return <Spinner label="Loading your projects…" />;

  const openAdmin = isFirm ? () => showPage(ADMIN_PAGE) : undefined;

  if (onAdminPage) {
    return (
      <React.Suspense fallback={<PageLoading />}>
        <AdminPage
          api={api}
          me={me}
          initialTab={adminTab}
          onBack={() => showPage(null)}
          backLabel={project ? `Back to ${project.name || "the project"}` : "Choose a project"}
          onOpenProjectSetup={(id) => {
            selectProject(id);
            showPage(SETUP_PAGE);
          }}
          onLogout={onLogout}
        />
      </React.Suspense>
    );
  }

  const newProjectDialog = me?.isAdmin ? (
    <NewProjectDialog
      api={api}
      open={newProjectOpen}
      onOpenChange={setNewProjectOpen}
      onCreated={openCreatedProject}
    />
  ) : null;

  if (!project) {
    return (
      <>
        <ProjectPickerPage
          projects={projects}
          lastProjectId={readLastProject()}
          me={me}
          notice={notice}
          onChoose={selectProject}
          onNewProject={me?.isAdmin ? openNewProject : undefined}
          onOpenAdmin={openAdmin}
          onLogout={onLogout}
        />
        {newProjectDialog}
      </>
    );
  }

  if (!kind) return <PageLoading />; // the kind waits for the project's kinds (see kindPending)

  if (onSetupPage) {
    return (
      <>
        <React.Suspense fallback={<PageLoading />}>
          <ItemKindProvider kind={kind}>
          <ProjectSetupPage
            key={project.id}
            kind={kind}
            api={api.forProject(project.id)}
            me={me}
            project={project}
            projects={projects}
            onSelectProject={selectProject}
            onShowProjects={showProjects}
            onBack={() => showPage(null)}
            onOpenHighlights={(hk) => {
              // the setup section's kind (its own switch); the highlights page reads App's kind
              if (typeof hk === "string" && hk !== kind) switchKind(hk);
              showPage(HIGHLIGHTS_PAGE);
            }}
            onEditViews={editViews}
            onNewProject={openNewProject}
            onOpenAdmin={openAdmin}
            onOpenFirmList={me?.isAdmin ? (person) => { writePeopleLink(person?.name || ""); showPage(ADMIN_PAGE); } : undefined}
            onOpenRecentSyncs={me?.isAdmin ? () => { writeServerTabLink(); showPage(ADMIN_PAGE); } : undefined}
            onProjectChanged={refreshProject}
            detailState={detailState}
            onRetryDetail={retryDetail}
            onLogout={onLogout}
            initialNotice={notice}
          />
          </ItemKindProvider>
        </React.Suspense>
        {newProjectDialog}
      </>
    );
  }

  if (onHighlightsPage) {
    return (
      <>
        <React.Suspense fallback={<Spinner label="Loading highlights…" />}>
          <ItemKindProvider kind={kind}>
          <HighlightsPage
            key={`${project.id}:${kind}`}
            kind={kind}
            api={api.forProject(project.id)}
            me={me}
            project={project}
            projects={projects}
            onSelectProject={selectProject}
            onShowProjects={showProjects}
            onNewProject={openNewProject}
            onOpenAdmin={openAdmin}
            onBack={() => showPage(null)}
            onProjectGone={recheckProjects}
            onLogout={onLogout}
          />
          </ItemKindProvider>
        </React.Suspense>
        {newProjectDialog}
      </>
    );
  }

  if (onDashboardPage) {
    return (
      <>
        <React.Suspense fallback={<PageLoading />}>
          <DashboardPage
            key={project.id}
            api={api.forProject(project.id)}
            me={me}
            project={project}
            projects={projects}
            initialScope={dashboardScope}
            onSelectProject={(id) => {
              setDashboardScope(null);
              clearDashboardParams(); // a scope belongs to the project it was chosen in
              selectProject(id);
            }}
            onShowProjects={showProjects}
            onNewProject={openNewProject}
            onOpenAdmin={openAdmin}
            onBack={() => showPage(null)}
            onLogout={onLogout}
          />
        </React.Suspense>
        {newProjectDialog}
      </>
    );
  }

  return (
    <>
      <React.Suspense fallback={<PageLoading />}>
        <ItemKindProvider kind={kind}>
        <MainPage
          key={`${project.id}:${kind}`}
          kind={kind}
          onSwitchKind={switchKind}
          onRefreshProject={refreshProject}
          api={api.forProject(project.id)}
          me={me}
          project={project}
          projects={projects}
          onSelectProject={selectProject}
          onShowProjects={showProjects}
          onOpenSetup={() => showPage(SETUP_PAGE)}
          onOpenHighlights={() => showPage(HIGHLIGHTS_PAGE)}
          onOpenDashboard={openDashboard}
          onNewProject={openNewProject}
          onOpenAdmin={openAdmin}
          onProjectGone={recheckProjects}
          initialEdit={initialEdit}
          onInitialEditDone={initialEditDone}
          onLogout={onLogout}
          initialNotice={notice}
        />
        </ItemKindProvider>
      </React.Suspense>
      {newProjectDialog}
    </>
  );
}

function App() {
  const { instance, inProgress } = useMsal();
  const isAuthenticated = useIsAuthenticated();
  const [loginError, setLoginError] = useState("");

  // Bearer token for the API: silent first, redirect when Entra needs the user.
  // `forceRefresh`: the live stream got a 401 with this token; ask Entra for a new one.
  const getToken = useCallback(async (opts) => {
    const account = instance.getActiveAccount() ?? instance.getAllAccounts()[0];
    if (!account) throw new AuthError(null);
    try {
      const result = await instance.acquireTokenSilent({
        scopes: apiScopes,
        account,
        ...(opts?.forceRefresh ? { forceRefresh: true } : {}),
      });
      return result.accessToken;
    } catch (err) {
      if (err instanceof InteractionRequiredAuthError) {
        await instance.acquireTokenRedirect({ scopes: apiScopes, account });
        throw new AuthError(null); // the page navigates away
      }
      throw err;
    }
  }, [instance]);

  const api = useMemo(() => createApi(getToken), [getToken]);

  const handleLogin = async () => {
    setLoginError("");
    try {
      await instance.loginRedirect({ scopes: apiScopes });
    } catch (err) {
      setLoginError(err?.message || "Sign-in failed");
    }
  };

  const handleLogout = async () => {
    await clearAllCaches(); // cached views, names and settings of every project (waits <= 1.5 s)
    const account = instance.getActiveAccount() ?? undefined;
    instance.logoutRedirect({ account, postLogoutRedirectUri: window.location.origin }).catch(() => {});
  };

  if (!isAuthenticated && inProgress !== InteractionStatus.None) {
    return <Spinner label="Checking sign-in…" />;
  }

  if (!isAuthenticated) {
    return (
      <LoginPage
        onLogin={handleLogin}
        loading={inProgress !== InteractionStatus.None}
        error={loginError}
      />
    );
  }

  return <CacheUserGate instance={instance}>
    <Workspace api={api} onLogout={handleLogout} />
  </CacheUserGate>;
}

/** Keys every browser cache by the signed-in user before anything reads one, so a shared PC
 * never shows the previous user's cached views (other users' entries are purged). */
const CACHE_USER_MAX_WAIT_MS = 1500;

function CacheUserGate({ instance, children }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let live = true;
    const account = instance.getActiveAccount() ?? instance.getAllAccounts()[0];
    const oid = account?.idTokenClaims?.oid || account?.localAccountId || null;
    // The purge waits on IndexedDB, which can hang (Safari, locked-down profiles): never let it
    // keep the app blank. The user key is set before the first await, so reads after the cap
    // already use this user's entries; the purge just finishes in the background.
    const cap = new Promise((resolve) => setTimeout(resolve, CACHE_USER_MAX_WAIT_MS));
    Promise.race([setCacheUser(oid), cap]).finally(() => { if (live) setReady(true); });
    return () => { live = false; };
  }, [instance]);
  return ready ? children : null;
}

export default App;
