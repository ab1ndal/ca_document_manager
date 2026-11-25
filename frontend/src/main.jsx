import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { EventType, PublicClientApplication } from '@azure/msal-browser'
import { MsalProvider } from '@azure/msal-react'
import './index.css'
import App from './App.jsx'
import './App.css'
import { msalConfig } from './lib/authConfig'

// One MSAL instance for the app's lifetime (module scope).
const pca = new PublicClientApplication(msalConfig);

pca.addEventCallback((event) => {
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
        <MsalProvider instance={pca}>
          <App />
        </MsalProvider>
      </StrictMode>,
    );
  });
