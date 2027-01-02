import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    // Port 3000 matches the backend's default ALLOWED_ORIGINS
    // (http://localhost:3000) so local dev works with no CORS config.
    port: 3000,
    host: "0.0.0.0",
    // Dev/preview mainly; production is static hosting (Vercel), unaffected.
    allowedHosts: true,
  },
  preview: { port: 3000, host: "0.0.0.0" },
  build: {
    rollupOptions: {
      output: {
        // Monaco is large; keep it in its own chunk for caching.
        manualChunks: {
          monaco: ["monaco-editor", "@monaco-editor/react"],
        },
      },
    },
  },
});
