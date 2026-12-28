import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "/portal/",
  plugins: [react()],
  server: { proxy: { "/api": process.env.FLOWGUARD_API_URL ?? "http://127.0.0.1:8000" } },
  test: { include: ["src/**/*.test.ts"] },
});
