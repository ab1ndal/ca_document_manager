import { defineConfig, searchForWorkspaceRoot } from 'vite'
import react from '@vitejs/plugin-react'
import path from "path";
import process from "node:process";
import { fileURLToPath } from "url";

const root = fileURLToPath(new URL(".", import.meta.url));

// Long-lived vendor chunks: they change only on a dependency bump, so a deploy of app code
// leaves them cached in the browser. The xlsx writer (src/lib/excel.js) stays split by its
// dynamic import (src/lib/loadExcel.js).
// Module ids use forward slashes on every OS (Vite normalizes them).
const VENDOR_CHUNKS = [
  ["ag-grid", /\/node_modules\/(ag-grid-community|ag-grid-react)\//],
  ["msal", /\/node_modules\/@azure\//],
  ["react", /\/node_modules\/(react|react-dom|scheduler)\//],
  ["ui", /\/node_modules\/(@radix-ui|lucide-react|class-variance-authority|clsx|tailwind-merge)\//],
];

function manualChunks(id) {
  for (const [name, pattern] of VENDOR_CHUNKS) if (pattern.test(id)) return name;
  return undefined;
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // The deployed build's id, sent with browser telemetry ("dev" for local builds).
  define: {
    __BUILD_ID__: JSON.stringify(process.env.VITE_BUILD_ID || process.env.GITHUB_SHA?.slice(0, 12) || "dev"),
  },
  // The dev server may read the views guide (docs/guides, imported with ?raw by the in-app help).
  server: {
    fs: { allow: [searchForWorkspaceRoot(root), path.resolve(root, "../docs/guides")] },
  },
  resolve: {
    alias: {
      "@": path.resolve(root, "src")
    }
  },
  build: {
    rollupOptions: {
      input: {
        main: path.resolve(root, "index.html"),
        redirect: path.resolve(root, "redirect.html"),
      },
      output: { manualChunks },
    },
  },
})
