import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 600 }, // three.js, loaded only with the desk
  server: { proxy: { "/api": "http://localhost:8000" } },
});
