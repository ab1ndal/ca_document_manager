import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from "path";
import { fileURLToPath } from "url";

const root = fileURLToPath(new URL(".", import.meta.url));

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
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
    },
  },
})
