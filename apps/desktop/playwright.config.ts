// SPDX-License-Identifier: AGPL-3.0-only
import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir: 'tests/e2e',
  workers: 1,
  timeout: 90000,
  expect: { timeout: 15000 },
  reporter: 'list',
  webServer: { command: 'pnpm dev:web', url: 'http://127.0.0.1:5173', reuseExistingServer: true },
  outputDir: '../../artifacts/e2e',
})
