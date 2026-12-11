import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import './App.css'
import { devAuthEnabled } from './lib/devAuth'
import { installGlobalHandlers } from './lib/telemetry'

// Browser errors and unhandled rejections are queued from the start (sent once App initialises
// telemetry with the api); the queue is flushed when the tab is hidden.
installGlobalHandlers(window);

const root = createRoot(document.getElementById('root'));

// The Entra path is loaded on demand so the local dev sign-in never imports MSAL or its config
// (which throws without VITE_ENTRA_*). `import.meta.env.DEV` is false in production builds, so the
// dev branch is removed from them.
if (import.meta.env.DEV && devAuthEnabled()) {
  import('./DevApp.jsx').then(({ default: DevApp }) => {
    root.render(
      <StrictMode>
        <ErrorBoundary>
          <DevApp />
        </ErrorBoundary>
      </StrictMode>,
    );
  });
} else {
  startWithEntra();
}

async function startWithEntra() {
  const [{ EventType, PublicClientApplication }, { MsalProvider }, { default: App }, { msalConfig }, { markFreshSignIn }] =
    await Promise.all([
      import('@azure/msal-browser'),
      import('@azure/msal-react'),
      import('./MsalApp.jsx'),
      import('./lib/authConfig'),
      import('./lib/projectPicker'),
    ]);

  // One MSAL instance for the app's lifetime (module scope).
  const pca = new PublicClientApplication(msalConfig);

  pca.addEventCallback((event) => {
    // MSAL raises LOGIN_SUCCESS only when an interactive sign-in added an account to this tab's
    // (sessionStorage) cache - not when an existing session reopens or a token is refreshed.
    // The workspace then opens "Choose a project" (see lib/projectPicker.js).
    if (event.eventType === EventType.LOGIN_SUCCESS) markFreshSignIn();
    const account = event.payload?.account;
    if (
      account &&
      (event.eventType === EventType.LOGIN_SUCCESS || event.eventType === EventType.ACQUIRE_TOKEN_SUCCESS)
    ) {
      pca.setActiveAccount(account);
    }
  });

  await pca
    .initialize()
    .then(() => {
      if (!pca.getActiveAccount()) {
        const [first] = pca.getAllAccounts();
        if (first) pca.setActiveAccount(first);
      }
    })
    .catch((err) => {
      // MsalProvider still renders; App shows the sign-in page with the error.
      console.error("MSAL initialize failed", err);
    })
    .finally(() => {
      root.render(
        <StrictMode>
          <ErrorBoundary>
            <MsalProvider instance={pca}>
              <App />
            </MsalProvider>
          </ErrorBoundary>
        </StrictMode>,
      );
    });
}
