// Build resources/openui/library.json from the shared OpenUI library (D-69).
// The Python backend reads the prompt and spec; the renderer uses the same schema module.
// Usage: node resources/tools/generate_openui.mjs [--check]
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

// lang-core samples prompt/parse usage to PostHog from Node; this tool never reports.
process.env.OPENUI_TELEMETRY_DISABLED = '1'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
const schema = resolve(root, 'apps/desktop/src/agentic/openui/schema.ts')
const output = resolve(root, 'resources/openui/library.json')
const { buildSpec } = await import(pathToFileURL(schema).href)
const langCore = JSON.parse(readFileSync(resolve(root, 'apps/desktop/node_modules/@openuidev/lang-core/package.json'), 'utf8'))
const text = JSON.stringify({ langCore: langCore.version, ...buildSpec() }, null, 2) + '\n'

if (process.argv.includes('--check')) {
  let current = ''
  try {
    current = readFileSync(output, 'utf8')
  } catch {
    // Missing output is reported as stale below.
  }
  if (current.replace(/\r\n/g, '\n') !== text) {
    console.error('resources/openui/library.json is stale; run: node resources/tools/generate_openui.mjs')
    process.exit(1)
  }
} else {
  mkdirSync(dirname(output), { recursive: true })
  writeFileSync(output, text, 'utf8')
  console.log(`wrote ${output}`)
}
