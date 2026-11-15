// SPDX-License-Identifier: AGPL-3.0-only
// Transpile Electron scripts for tests; the Vue renderer always runs in Vite dev mode.
import ts from '../../apps/desktop/node_modules/typescript/lib/typescript.js'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
const root = resolve(import.meta.dirname, '../../apps/desktop')
for (const file of ['main/index', 'main/backend', 'preload/index']) {
  const main = file.startsWith('main')
  const source = readFileSync(`${root}/electron/${file}.ts`, 'utf8').replace(
    "from './backend'",
    "from './backend.js'",
  )
  const result = ts.transpileModule(source, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: main ? ts.ModuleKind.ESNext : ts.ModuleKind.CommonJS,
    },
  }).outputText
  mkdirSync(`${root}/out/${file.split('/')[0]}`, { recursive: true })
  writeFileSync(`${root}/out/${file}${main ? '.js' : '.cjs'}`, result)
}
