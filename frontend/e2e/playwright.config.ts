import { defineConfig } from "@playwright/test";

const baseURL = process.env.PILOT_E2E_BASE_URL ?? "http://127.0.0.1:8012";
const executablePath = process.env.PILOT_E2E_CHROME_EXECUTABLE;

export default defineConfig({
  testDir: ".",
  testMatch: "**/*.spec.ts",
  outputDir: process.env.PILOT_E2E_OUTPUT_DIR ?? "test-results",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  expect: {
    timeout: 10_000,
  },
  use: {
    baseURL,
    headless: true,
    trace: "retain-on-failure",
    launchOptions:
      executablePath === undefined
        ? undefined
        : {
            executablePath,
          },
  },
});
