const tenant = import.meta.env.VITE_ENTRA_TENANT_ID;

export const msalConfig = {
  auth: {
    clientId: import.meta.env.VITE_ENTRA_CLIENT_ID,
    authority: `https://login.microsoftonline.com/${tenant}`,
    redirectUri: `${window.location.origin}/redirect.html`,
  },
  cache: { cacheLocation: "sessionStorage" },
};

export const apiScopes = [import.meta.env.VITE_ENTRA_API_SCOPE].filter(Boolean);
