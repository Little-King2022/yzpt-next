import { defineConfig } from '@playwright/test'
const port = Number(process.env.YZPT_E2E_PORT || 5173)
export default defineConfig({
  testDir: 'tests/e2e',
  workers: 1,
  timeout: 90000,
  expect: { timeout: 15000 },
  reporter: 'list',
  webServer: {
    command: `pnpm exec vite --host 127.0.0.1 --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: true,
  },
  outputDir: '../../artifacts/e2e',
})
