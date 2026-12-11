import { devAuthEnabled } from "./devAuth";

const tenant = import.meta.env.VITE_ENTRA_TENANT_ID;
// The local dev sign-in (lib/devAuth.js) runs without Entra settings.
if (!(import.meta.env.DEV && devAuthEnabled()) && (!import.meta.env.VITE_ENTRA_CLIENT_ID || !tenant)) {
  throw new Error(
    "Missing VITE_ENTRA_CLIENT_ID or VITE_ENTRA_TENANT_ID: set them in frontend/.env.local"
  );
}

export const msalConfig = {
  auth: {
    clientId: import.meta.env.VITE_ENTRA_CLIENT_ID,
    authority: `https://login.microsoftonline.com/${tenant}`,
    redirectUri: `${window.location.origin}/redirect.html`,
  },
  cache: { cacheLocation: "sessionStorage" },
};

export const apiScopes = [import.meta.env.VITE_ENTRA_API_SCOPE].filter(Boolean);
