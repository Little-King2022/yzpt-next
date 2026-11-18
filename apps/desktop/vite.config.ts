import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { pdfAssets } from './pdf-assets'
export default defineConfig({
  plugins: [vue(), pdfAssets()],
  cacheDir: process.env.YZPT_E2E_PORT ? `node_modules/.vite-e2e-${process.env.YZPT_E2E_PORT}` : undefined,
})
