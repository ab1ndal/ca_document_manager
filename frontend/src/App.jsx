import React, { useCallback, useEffect, useMemo, useState } from "react";
import { InteractionRequiredAuthError, InteractionStatus } from "@azure/msal-browser";
import { useIsAuthenticated, useMsal } from "@azure/msal-react";
import MainPage from "./pages/MainPage";
import LoginPage from "./pages/LoginPage";
import { apiScopes } from "./lib/authConfig";
import { AuthError, createApi } from "./lib/api";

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

function App() {
  const { instance, inProgress } = useMsal();
  const isAuthenticated = useIsAuthenticated();
  const [loginError, setLoginError] = useState("");
  const [accNotice] = useState(readAccNotice);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.has("acc")) {
      url.searchParams.delete("acc");
      window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
    }
  }, []);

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
    const account = instance.getActiveAccount() ?? undefined;
    instance.logoutRedirect({ account, postLogoutRedirectUri: window.location.origin }).catch(() => {});
  };

  if (!isAuthenticated && inProgress !== InteractionStatus.None) {
    return (
      <div className="flex min-h-screen w-full flex-col items-center justify-center gap-4">
        <div className="h-10 w-10 animate-spin rounded-full border-4 border-slate-300 border-t-sky-600 motion-reduce:animate-none" aria-hidden="true" />
        <p className="text-sm text-slate-600" role="status">Checking sign-in…</p>
      </div>
    );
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

  return <MainPage api={api} onLogout={handleLogout} initialNotice={accNotice} />;
}

export default App;
