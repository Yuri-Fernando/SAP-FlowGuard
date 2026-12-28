import { defineConfig, devices } from "@playwright/test";

// Roda contra a stack no ar (docker compose). Os testes mudam dados, então são em série.
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 40_000,
  retries: 0,
  reporter: process.env.CI
    ? [["list"], ["junit", { outputFile: "test-results/junit.xml" }], ["html", { open: "never" }]]
    : [["list"], ["junit", { outputFile: "test-results/junit.xml" }]],
  use: {
    baseURL: process.env.PORTAL_URL ?? "http://127.0.0.1:8000",
    trace: "retain-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1280, height: 900 },
  },
});
