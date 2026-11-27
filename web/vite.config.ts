import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server proxies API calls so the browser talks to one origin:
//   /api, /health  -> Backend (FastAPI + LangGraph, :8000)
//   /asr/*         -> ASR service (Qwen3 + pyannote, :8001), prefix stripped
const BACKEND = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
const ASR = process.env.ASR_URL ?? "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180, // 5173 is often taken by other Vite apps
    proxy: {
      "/api": { target: BACKEND, changeOrigin: true },
      "/health": { target: BACKEND, changeOrigin: true },
      "/asr": {
        target: ASR,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/asr/, ""),
      },
    },
  },
});
