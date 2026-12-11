import React, { useEffect, useMemo, useState } from "react";
import { Workspace } from "./App";
import { createApi } from "./lib/api";
import { DEV_BANNER, DEV_TOKEN } from "./lib/devAuth";
import { clearAllCaches, setCacheUser } from "./lib/viewCache";

// The purge waits on IndexedDB, which can hang: never keep the app blank (as CacheUserGate in App.jsx).
const CACHE_USER_MAX_WAIT_MS = 1500;

const getToken = async () => DEV_TOKEN;

/** The app without Entra (see lib/devAuth.js): a fixed dev user, no MSAL, sign out reloads. */
function DevApp() {
  const api = useMemo(() => createApi(getToken), []);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let live = true;
    const cap = new Promise((resolve) => setTimeout(resolve, CACHE_USER_MAX_WAIT_MS));
    Promise.race([setCacheUser(DEV_TOKEN), cap]).finally(() => { if (live) setReady(true); });
    return () => { live = false; };
  }, []);
  const handleLogout = async () => {
    await clearAllCaches();
    window.location.reload();
  };
  return (
    <>
      <div role="status" className="bg-amber-100 px-3 py-1 text-center text-xs font-medium text-amber-900">
        {DEV_BANNER}
      </div>
      {ready ? <Workspace api={api} onLogout={handleLogout} /> : null}
    </>
  );
}

export default DevApp;
