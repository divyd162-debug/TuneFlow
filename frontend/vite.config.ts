import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const ALLOWED_LOCAL_TEST_HOSTS = [
  "localhost",
  "127.0.0.1",
  "app.localhost",
  "app.tuneflow.test",
];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    allowedHosts: ALLOWED_LOCAL_TEST_HOSTS,
  },
  preview: {
    port: 5173,
    allowedHosts: ALLOWED_LOCAL_TEST_HOSTS,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.ts",
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
  },
});
