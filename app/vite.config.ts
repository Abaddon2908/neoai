import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri ожидает фиксированный порт в режиме разработки
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 1420, strictPort: true, proxy: { "/api": "http://127.0.0.1:17860" } },
  build: { target: "es2021", outDir: "dist", chunkSizeWarningLimit: 2000 },
});
