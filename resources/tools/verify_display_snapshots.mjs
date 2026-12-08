/** Exact public Transcript parity: persisted SSE vs compact snapshots, using the real reducer. */
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'
import { createHash } from 'node:crypto'
import { isDeepStrictEqual } from 'node:util'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const require = createRequire(resolve(root, 'apps/desktop/package.json'))
const ts = require('typescript')
const { reactive } = require('vue')
const source = readFileSync(resolve(root, 'apps/desktop/src/agentic/agui.ts'), 'utf8')
const module = {}
new Function('exports', 'require', ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText)(module, id => id === '../api/client' ? {
  authorizedFetch() { throw new Error('Offline verification must not call the backend') },
} : require(id))
const args = process.argv.slice(2)
if (!args.length) throw new Error('Pass one or more benchmark result directories')
const hash = text => createHash('sha256').update(text).digest('hex')
const stable = value => value && typeof value === 'object'
  ? Array.isArray(value) ? value.map(stable) : Object.fromEntries(Object.keys(value).sort().map(key => [key, stable(value[key])]))
  : value
for (const directory of args.map(path => resolve(path))) {
  const report = JSON.parse(readFileSync(resolve(directory, 'results.json'), 'utf8'))
  const cases = []
  for (const entry of report.cases) {
    const fixture = JSON.parse(readFileSync(resolve(directory, entry.fixture), 'utf8'))
    const events = []
    let cursor = 0
    for (const frame of fixture.sse.split(/\r?\n\r?\n/)) {
      const { id, data } = module.parseFrame(frame)
      if (!data) continue
      if (id != null && Number.isFinite(id)) {
        if (id <= cursor) continue
        cursor = id
      }
      events.push(data)
    }
    function apply(strings, finalCursor) {
      const value = reactive(module.emptyTranscript(fixture.run_id))
      const started = performance.now()
      for (const raw of strings) {
        const event = module.parseEvent(raw)
        if (event) module.applyEvent(value, event)
        else value.invalidEvents++
      }
      value.cursor = finalCursor
      return { value: JSON.parse(JSON.stringify(value)), ms: performance.now() - started }
    }
    const compact = fixture.snapshot.events.map(event => JSON.stringify(event))
    const before = apply(events, cursor)
    const after = apply(compact, fixture.snapshot.cursor)
    // A snapshot may safely advance over filtered frames that had no public SSE output.
    if (after.value.cursor < before.value.cursor) throw new Error(`Snapshot cursor went backwards: ${fixture.run_id}`)
    const beforeState = { ...before.value, cursor: 0 }, afterState = { ...after.value, cursor: 0 }
    if (!isDeepStrictEqual(beforeState, afterState)) {
      writeFileSync(resolve(directory, `${entry.fixture}.mismatch.json`), JSON.stringify({ before, after }, null, 2))
      throw new Error(`Display mismatch: ${fixture.run_id}`)
    }
    const samples = { sse: [], snapshot: [] }
    for (let index = 0; index < 5; index++) {
      for (const kind of index % 2 ? ['snapshot', 'sse'] : ['sse', 'snapshot']) {
        const result = apply(kind === 'sse' ? events : compact, cursor)
        samples[kind].push(result.ms)
      }
    }
    cases.push({ run_id: fixture.run_id, equivalent: true, input_events: events.length,
      compact_events: compact.length, blocks: before.value.blocks.length, invalid_events: before.value.invalidEvents,
      replay_cursor: cursor, snapshot_cursor: fixture.snapshot.cursor,
      output_sha256: hash(JSON.stringify(stable(beforeState))), parse_reduce_samples_ms: samples })
  }
  writeFileSync(resolve(directory, 'frontend-equivalence.json'), JSON.stringify({
    reducer_sha256: hash(source), boundary: 'Vue reactive parse/reduce; excludes HTTP and DOM', cases,
  }, null, 2) + '\n')
  console.log(JSON.stringify({ directory, cases: cases.length, equivalent: true }))
}
