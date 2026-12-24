
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: process.env.MOVDET_DEV_API_URL ?? "http://127.0.0.1:8000",
        changeOrigin: true,
        // DIP-59: forward the camera WebSocket (/api/cameras/{id}/stream).
        ws: true,
      },
    },
  },
});
