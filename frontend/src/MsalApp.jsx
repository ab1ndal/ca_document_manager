import React, { useCallback, useEffect, useMemo, useState } from "react";
import { InteractionRequiredAuthError, InteractionStatus } from "@azure/msal-browser";
import { useIsAuthenticated, useMsal } from "@azure/msal-react";
import LoginPage from "./pages/LoginPage";
import { Spinner, Workspace } from "./App";
import { apiScopes } from "./lib/authConfig";
import { AuthError, createApi } from "./lib/api";
import { clearAllCaches, setCacheUser } from "./lib/viewCache";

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
