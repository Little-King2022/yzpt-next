/** Replay real, read-only workspace snapshots through both AG-UI reducers. No Vue build. */
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { DatabaseSync } from 'node:sqlite'
import { createHash } from 'node:crypto'
import { cpus, platform, release } from 'node:os'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const require = createRequire(resolve(root, 'apps/desktop/package.json'))
const ts = require('typescript')
const { reactive } = require('vue')
const args = process.argv.slice(2)
const option = (name, fallback) => args.includes(name) ? args[args.indexOf(name) + 1] : fallback
const baselineRoot = resolve(option('--baseline', resolve(root, 'artifacts/performance/baseline-source')))
const snapshotRoot = resolve(option('--snapshots', resolve(root, 'artifacts/performance/snapshots')))
const output = resolve(option('--output', resolve(root, 'artifacts/performance/frontend-results.json')))
const rounds = Number(option('--rounds', '7'))
const runsPerWorkspace = Number(option('--runs', '3'))
const workspaceIds = option('--workspaces', '01,02,03').split(',')

function loadReducer(sourceRoot) {
  const path = resolve(sourceRoot, 'apps/desktop/src/agentic/agui.ts')
  const source = readFileSync(path, 'utf8')
  const code = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText
  const exports = {}
  const localRequire = (id) => id === '../api/client'
    ? { authorizedFetch() { throw new Error('Benchmark must not contact a live backend') } }
    : require(id)
  new Function('exports', 'require', code)(exports, localRequire)
  return { ...exports, sha256: hash(source) }
}
function hash(value) {
  return createHash('sha256').update(value).digest('hex')
}
function summary(samples) {
  const sorted = [...samples].sort((a, b) => a - b)
  return { samples_ms: samples, median_ms: sorted[Math.floor(sorted.length / 2)],
    min_ms: sorted[0], p95_ms: sorted[Math.ceil(sorted.length * 0.95) - 1] }
}
const baseline = loadReducer(baselineRoot)
const optimized = loadReducer(root)
function replay(module, runId, events, strings, parse) {
  const transcript = reactive(module.emptyTranscript(runId))
  const started = performance.now()
  if (parse) {
    for (const data of strings) {
      const event = module.parseEvent(data)
      if (event) module.applyEvent(transcript, event)
      else transcript.invalidEvents++
    }
  } else {
    for (const event of events) module.applyEvent(transcript, event)
  }
  return { ms: performance.now() - started, json: JSON.stringify(transcript), blocks: transcript.blocks.length }
}
const report = { generated_at: new Date().toISOString(), node: process.version,
  os: `${platform()} ${release()}`, cpu: cpus()[0]?.model, rounds, workload: 'real persisted AG-UI traces',
  boundary: 'Vue-reactive transcript parse/reduce only; excludes network, server, component mounting and paint',
  source_sha256: { baseline: baseline.sha256, optimized: optimized.sha256 }, cases: [] }
for (const workspace of workspaceIds) {
  const db = new DatabaseSync(resolve(snapshotRoot, workspace, 'yzpt.db'), { readOnly: true })
  try {
    const largest = db.prepare(`SELECT run_id, COUNT(*) AS events FROM run_event
      WHERE json_extract(data, '$.type') = 'agui' GROUP BY run_id ORDER BY events DESC LIMIT ?`).all(runsPerWorkspace)
    for (const run of largest) {
      const events = db.prepare(`SELECT data FROM run_event WHERE run_id = ?
        AND json_extract(data, '$.type') = 'agui' ORDER BY event_id`).all(run.run_id)
        .map(row => JSON.parse(row.data).payload)
      const strings = events.map(event => JSON.stringify(event))
      const entry = { workspace, run_id: run.run_id, events: events.length,
        payload_bytes: strings.reduce((sum, data) => sum + Buffer.byteLength(data), 0),
        input_sha256: hash(strings.join('\n')), measurements: {} }
      for (const [name, parse] of [['reduce', false], ['parse_and_reduce', true]]) {
        const reference = replay(baseline, run.run_id, events, strings, parse)
        const initial = replay(optimized, run.run_id, events, strings, parse)
        if (reference.json !== initial.json) throw new Error(`Transcript mismatch: ${workspace}/${run.run_id}/${name}`)
        const samples = { baseline: [], optimized: [] }
        for (let index = 0; index < rounds; index++) {
          const order = index % 2 ? ['optimized', 'baseline'] : ['baseline', 'optimized']
          for (const version of order) {
            const value = replay(version === 'baseline' ? baseline : optimized, run.run_id, events, strings, parse)
            if (value.json !== reference.json) throw new Error(`Non-equivalent replay: ${version}`)
            samples[version].push(value.ms)
          }
        }
        const before = summary(samples.baseline), after = summary(samples.optimized)
        entry.measurements[name] = { baseline: before, optimized: after,
          speedup: before.median_ms / after.median_ms, equivalent: true,
          output_sha256: hash(reference.json), blocks: reference.blocks }
      }
      report.cases.push(entry)
      console.log(JSON.stringify({ workspace, events: entry.events,
        reducer_speedup: entry.measurements.reduce.speedup,
        parse_reduce_speedup: entry.measurements.parse_and_reduce.speedup }))
    }
  } finally { db.close() }
}
mkdirSync(dirname(output), { recursive: true })
writeFileSync(output, JSON.stringify(report, null, 2) + '\n')
console.log(`Saved ${report.cases.length} cases to ${output}`)
