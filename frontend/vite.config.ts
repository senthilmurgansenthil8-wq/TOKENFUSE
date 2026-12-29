import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Dev server on the default Vite port (5173, already in backend CORS
// defaults). /api is proxied to the FastAPI backend so the frontend can
// use same-origin relative URLs in development; in production builds set
// VITE_API_BASE_URL to the backend origin instead.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
  },
});
