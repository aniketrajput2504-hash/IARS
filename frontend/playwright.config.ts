import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:4173",
    trace: "on-first-retry",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        channel: process.env.CI ? undefined : (process.env.PW_CHANNEL ?? "chrome"),
      },
    },
  ],
  ...(process.env.PW_EXTERNAL_SERVER
    ? {}
    : {
        webServer: {
          command:
            "node node_modules/vite/bin/vite.js preview --port 4173 --host 127.0.0.1 --strictPort",
          url: "http://127.0.0.1:4173",
          reuseExistingServer: !process.env.CI,
          timeout: 30000,
        },
      }),
});
