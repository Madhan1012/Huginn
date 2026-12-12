import path from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const here = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [react()],
  // Assets are served by FastAPI under /static/.
  base: "/static/",
  build: {
    // Pre-compiled bundle ships inside the Python wheel.
    outDir: path.resolve(here, "../src/huginn/web/static"),
    emptyOutDir: true,
  },
  server: {
    // Dev convenience: proxy API calls to a locally running `huginn ui`.
    proxy: {
      "/api": "http://127.0.0.1:7474",
    },
  },
});
