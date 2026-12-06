import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { EventType, PublicClientApplication } from '@azure/msal-browser'
import { MsalProvider } from '@azure/msal-react'
import './index.css'
import App from './App.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import './App.css'
import { msalConfig } from './lib/authConfig'
import { markFreshSignIn } from './lib/projectPicker'
import { installGlobalHandlers } from './lib/telemetry'

// Browser errors and unhandled rejections are queued from the start (sent once App initialises
// telemetry with the api); the queue is flushed when the tab is hidden.
installGlobalHandlers(window);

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

const root = createRoot(document.getElementById('root'));

pca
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
