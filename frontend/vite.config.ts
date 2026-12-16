// SPDX-License-Identifier: GPL-3.0-or-later
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const backend = process.env.OSM_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api/ws": { target: backend.replace(/^http/, "ws"), ws: true },
      "/api": backend,
      "/art": backend,
      "/stream.mp3": backend,
      "/stream.m3u": backend,
    },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
