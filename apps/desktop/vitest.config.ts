import { defineConfig } from 'vitest/config'
// lang-core samples parse/prompt usage to PostHog when running under Node; tests never report.
export default defineConfig({ test: { include: ['tests/unit/**/*.test.ts'], env: { OPENUI_TELEMETRY_DISABLED: '1' } } })
