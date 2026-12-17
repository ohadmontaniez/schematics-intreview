import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api":
        (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env
          ?.VITE_API_TARGET ?? "http://localhost:8000",
    },
  },
});
