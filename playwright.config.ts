import { defineConfig, devices } from '@playwright/test'

// Post-deploy smoke test, run against a live site: `npm run smoke`, or
// `SMOKE_URL=http://localhost:4173 npm run smoke` for another one. Files are
// named *.smoke.ts so Vitest never picks them up.
export default defineConfig({
  testDir: 'smoke',
  testMatch: '**/*.smoke.ts',
  // Long enough for a slow first answer from a server that just restarted.
  timeout: 60_000,
  retries: process.env.CI ? 2 : 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    ...devices['Desktop Chrome'],
    baseURL: process.env.SMOKE_URL ?? 'https://esri-exporter-web.onrender.com',
    trace: 'retain-on-failure',
  },
})
