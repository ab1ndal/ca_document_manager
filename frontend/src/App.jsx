import React, { useCallback, useEffect, useMemo, useState } from "react";
import { InteractionRequiredAuthError, InteractionStatus } from "@azure/msal-browser";
import { useIsAuthenticated, useMsal } from "@azure/msal-react";
import MainPage from "./pages/MainPage";
import LoginPage from "./pages/LoginPage";
import NoProjectsPage from "./pages/NoProjectsPage";
import { Button } from "./components/ui/button";
import { apiScopes } from "./lib/authConfig";
import { AuthError, TimeoutError, createApi } from "./lib/api";
import { clearAllCaches } from "./lib/viewCache";
import { pickProjectId, readLastProject, readLocation, saveLastProject, writeLocation } from "./lib/projects";

const LOAD_TIMEOUT_MS = 8000;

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
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  if (err instanceof TimeoutError) return "The server is taking too long to answer.";
  if (err?.status === 0) return "Can't reach the server.";
  if (err?.status === 503) return "The database is unavailable right now.";
  return "Couldn't load your projects.";
}

function CenteredStatus({ children }) {
  return (
    <div className="flex min-h-screen w-full flex-col items-center justify-center gap-4 bg-gradient-to-br from-white via-slate-50 to-sky-50 px-6 text-center">
      {children}
    </div>
  );
}

function Spinner({ label }) {
  return (
    <CenteredStatus>
      <div className="h-10 w-10 animate-spin rounded-full border-4 border-slate-300 border-t-sky-600 motion-reduce:animate-none" aria-hidden="true" />
      <p className="text-sm text-slate-600" role="status">{label}</p>
    </CenteredStatus>
  );
}

/**
 * Signed in: loads /api/me and the visible projects once, keeps the selected project in the URL
 * (`?project=`) and localStorage, and renders that project's page. The selected project's
 * detail (connection, sync) loads in the background; the list entry already carries the
 * permissions, so the page never waits for it.
 */
function Workspace({ api, onLogout }) {
  const [me, setMe] = useState(null);
  const [projects, setProjects] = useState(null); // null = loading
  const [loadError, setLoadError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [projectId, setProjectId] = useState(null);
  const [detail, setDetail] = useState(null); // {id, data}
  const [accNotice, setAccNotice] = useState(readAccNotice);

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
        setProjectId(pickProjectId(list, readLocation().projectId, readLastProject()));
      })
      .catch((err) => {
        if (!cancelled) setLoadError(err);
      });
    return () => {
      cancelled = true;
    };
  }, [api, attempt]);

  useEffect(() => {
    if (!projectId) return undefined;
    writeLocation({ projectId, page: readLocation().page });
    saveLastProject(projectId);
    let cancelled = false;
    api
      .forProject(projectId)
      .get("", { timeoutMs: LOAD_TIMEOUT_MS })
      .then((data) => !cancelled && setDetail({ id: projectId, data }))
      .catch(() => {}); // the list entry (name, status, permissions) is enough to work with
    return () => {
      cancelled = true;
    };
  }, [api, projectId]);

  const project = useMemo(() => {
    const entry = projects?.find((p) => p.id === projectId);
    if (!entry) return null;
    return detail?.id === projectId ? { ...entry, ...detail.data } : entry;
  }, [projects, projectId, detail]);

  const selectProject = useCallback((id) => {
    setAccNotice(null); // the OAuth notice belongs to the project it came back for
    setProjectId(id);
  }, []);

  if (loadError) {
    return (
      <CenteredStatus>
        <p className="text-base font-medium text-slate-800" role="alert">{describeProjectsError(loadError)}</p>
        <div className="flex gap-3">
          <Button
            onClick={() => {
              setLoadError(null);
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </Button>
          <Button variant="outline" onClick={onLogout}>Sign out</Button>
        </div>
      </CenteredStatus>
    );
  }
  if (projects === null) return <Spinner label="Loading your projects…" />;
  if (!project) return <NoProjectsPage me={me} onLogout={onLogout} />;

  return (
    <MainPage
      key={project.id}
      api={api.forProject(project.id)}
      me={me}
      project={project}
      projects={projects}
      onSelectProject={selectProject}
      onLogout={onLogout}
      initialNotice={accNotice}
    />
  );
}

function App() {
  const { instance, inProgress } = useMsal();
  const isAuthenticated = useIsAuthenticated();
  const [loginError, setLoginError] = useState("");

  // Bearer token for the API: silent first, redirect when Entra needs the user.
  const getToken = useCallback(async () => {
    const account = instance.getActiveAccount() ?? instance.getAllAccounts()[0];
    if (!account) throw new AuthError(null);
    try {
      const result = await instance.acquireTokenSilent({ scopes: apiScopes, account });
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

  const handleLogout = () => {
    clearAllCaches(); // cached views, names and settings of every project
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

  return <Workspace api={api} onLogout={handleLogout} />;
}

export default App;
