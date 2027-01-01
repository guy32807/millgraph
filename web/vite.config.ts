import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { publicSite } from "./demo/site";

export default defineConfig(({ mode }) => ({
  plugins: [react(), ...(mode === "demo" ? [publicSite()] : [])],
  resolve: { alias: mode === "demo" ? [] : [{ find: /^\.\.\/demo\/client$/, replacement: new URL("demo/none.ts", import.meta.url).pathname }] },
  worker: { format: "es" },
  optimizeDeps: { exclude: ["@electric-sql/pglite", "oxigraph"] },
  // In development the browser talks to one address, as it does in production, so cookies work and CORS isn't needed.
  server: { port: 4301, strictPort: true, proxy: { "/api": "http://localhost:9300" } },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
}));
