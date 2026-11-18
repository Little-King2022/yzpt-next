import { resolve } from 'node:path'
import { normalizePath } from 'vite'
import { viteStaticCopy } from 'vite-plugin-static-copy'

/** Ship PDF.js CMaps and standard fonts locally. */
export const pdfAssets = () =>
  viteStaticCopy({
    targets: ['cmaps', 'standard_fonts'].map((directory) => ({
      src: normalizePath(resolve(import.meta.dirname, 'node_modules/pdfjs-dist', directory, '*')),
      dest: `pdfjs/${directory}`,
      rename: { stripBase: true },
    })),
  })
