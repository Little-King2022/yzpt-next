import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
// lang-core samples parse/prompt usage to PostHog when running under Node; tests never report.
export default defineConfig({ plugins: [vue()], test: { include: ['tests/unit/**/*.test.ts'], env: { OPENUI_TELEMETRY_DISABLED: '1' } } })
