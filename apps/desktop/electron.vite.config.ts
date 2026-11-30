import { defineConfig, externalizeDepsPlugin } from 'electron-vite'
import vue from '@vitejs/plugin-vue'
import { pdfAssets } from './pdf-assets'
export default defineConfig({
  main: {
    plugins: [externalizeDepsPlugin()],
    build: { rollupOptions: { input: 'electron/main/index.ts' } },
  },
  preload: {
    plugins: [externalizeDepsPlugin()],
    build: {
      rollupOptions: {
        input: { index: 'electron/preload/index.ts', launch: 'electron/preload/launch.ts' },
        output: { format: 'cjs', entryFileNames: '[name].cjs' },
      },
    },
  },
  renderer: {
    root: '.',
    plugins: [vue(), pdfAssets()],
    build: { rollupOptions: { input: { index: 'index.html', launch: 'launch.html' } } },
    server: { host: '127.0.0.1' },
  },
})
