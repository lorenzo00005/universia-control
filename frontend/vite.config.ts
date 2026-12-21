import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/auth": backend,
      "/numbers": backend,
      "/conversations": backend,
      "/stages": backend,
      "/users": backend,
      "/conversions": backend,
      "/track": backend,
      "/system": backend,
      "/landings": backend,
      "/bot": backend,
      "/uploads": backend,
      "^/l/": backend,
      "/ws": { target: backend, ws: true },
    },
  },
});
