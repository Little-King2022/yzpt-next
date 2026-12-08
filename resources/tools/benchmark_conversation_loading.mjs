/** Real Electron eager/on-demand history comparison on isolated copies, using Vite only. */
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { DatabaseSync } from 'node:sqlite'
import { createHash } from 'node:crypto'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const desktop = resolve(root, 'apps/desktop')
const require = createRequire(resolve(desktop, 'package.json'))
const { _electron: electron } = require('@playwright/test')
const { createServer } = await import(pathToFileURL(require.resolve('vite')).href)
const args = process.argv.slice(2)
const option = (name, fallback) => args.includes(name) ? args[args.indexOf(name) + 1] : fallback
const baseline = resolve(option('--baseline', resolve(root, 'artifacts/performance-next/baseline-source')))
const baselineApp = option('--baseline-app', '')
const botState = option('--bot-state', '')
const reuseData = args.includes('--reuse-data')
const traceStartup = args.includes('--trace-startup')
const idleObservation = Number(option('--idle-ms', '1500'))
const snapshot = resolve(option('--snapshot', resolve(root, 'artifacts/performance/snapshots/01/yzpt.db')))
const rounds = Number(option('--rounds', '3'))
const timeout = Number(option('--timeout-ms', '600000'))
const port = Number(option('--port', '5213'))
const variants = option('--variants', 'baseline,optimized').split(',')
const directory = resolve(option('--output-dir', resolve(root, `artifacts/performance/ui-${Date.now()}`)))
const dataDirectory = resolve(option('--data-dir', directory))
mkdirSync(directory, { recursive: true })
const source = new DatabaseSync(snapshot, { readOnly: true })
const cursors = Object.fromEntries(source.prepare(`SELECT r.run_id, MAX(r.event_id) AS cursor
  FROM run_event r JOIN agent_run a ON a.id=r.run_id WHERE json_extract(a.data,'$.conversation_id')='bot-main'
  AND json_extract(r.data,'$.type')='agui' GROUP BY r.run_id`).all().map(row => [row.run_id, row.cursor]))
const artifacts = source.prepare("SELECT data FROM entity WHERE kind='artifact'").all().map(row => JSON.parse(row.data))
const recentRunIds = source.prepare(`SELECT id FROM agent_run
  WHERE json_extract(data,'$.conversation_id')='bot-main' AND json_extract(data,'$.parent_run_id') IS NULL
  ORDER BY json_extract(data,'$.created_at') DESC, json_extract(data,'$.archive_index') DESC LIMIT 3`).all().map(row => row.id)
const latestRun = recentRunIds[0]
const sourceRevision = source.prepare('SELECT version_num FROM alembic_version').get()?.version_num
source.close()
const inventoryPath = resolve(root, 'artifacts/performance/inventory.json')
const inventory = existsSync(inventoryPath) ? JSON.parse(readFileSync(inventoryPath, 'utf8')) : []
const artifactSnapshot = resolve(option('--artifact-snapshot', snapshot))
const original = inventory.find(item => resolve(item.snapshot, 'yzpt.db') === artifactSnapshot)?.source
const delegationRows = botState ? (() => {
  const db = new DatabaseSync(resolve(botState), { readOnly: true })
  try {
    const rows = db.prepare('SELECT * FROM bot_delegation ORDER BY updated_at DESC').all()
    if (rows.some(row => !['completed', 'failed', 'cancelled', 'interrupted'].includes(row.status)))
      throw new Error('The benchmark only imports terminal delegation records; active tasks are not restored.')
    return rows
  } finally { db.close() }
})() : []
const report = { generated_at: new Date().toISOString(), node: process.version, rounds,
  workload: 'real bot-main history in an isolated SQLite copy; default Electron window and light theme',
  boundary: 'native visible latest content, then idle observation; older history explicitly requested by scrolling; complete transcript equality checked independently of DOM window size',
  idle_observation_ms: idleObservation,
  visibility_boundary: 'latest content requires native BrowserWindow visibility and renderer viewport intersection; cold latest-complete also waits for native visibility',
  diagnostic_startup_trace: traceStartup,
  backend: baselineApp ? 'baseline frontend/backend versus optimized frontend/backend'
    : 'current backend held constant for both frontend variants',
  sqlite_revision_before: sourceRevision,
  startup_database: reuseData ? 'existing isolated database; fresh process after prior migration' : 'new isolated copy; includes any required migration',
  isolated_data_directory: dataDirectory,
  delegation_history: { records: delegationRows.length, source: botState ? resolve(botState) : null,
    mode: 'terminal records only; project metadata read from snapshots; modelops metadata remains the saved record' },
  snapshot_sha256: createHash('sha256').update(readFileSync(snapshot)).digest('hex'),
  recent_run_ids_newest_first: recentRunIds,
  variants: [] }

function startupProbe(latestId) {
  if (window.__performanceStartup) return
  performance.setResourceTimingBufferSize(10000)
  const probe = window.__performanceStartup = { navigation_origin: performance.timeOrigin,
    installed_ms: performance.now(), mounted_ms: null, latest_content_paint_ms: null,
    first_visible_assistant_run_id: null, initial_mounted_turn_ids: null,
    mounted_before_probe: !!document.querySelector('.conversation') }
  window.yzpt?.backend().then(() => { probe.backend_ready_ms = performance.now() })
  document.addEventListener('DOMContentLoaded', () => { probe.dom_content_loaded_ms = performance.now() }, { once: true })
  document.fonts.ready.then(() => { probe.fonts_ready_ms = performance.now() })
  probe.pending = false
  const sample = () => {
    if (probe.mounted_ms === null && document.querySelector('.conversation')) probe.mounted_ms = performance.now()
    if (probe.initial_mounted_turn_ids === null) {
      const turns = [...document.querySelectorAll('.messages .turn[data-run]')]
      if (turns.length) probe.initial_mounted_turn_ids = turns.map(node => node.dataset.run)
    }
    const nativeVisibility = window.__performanceNativeVisibility
    if (nativeVisibility?.visible && probe.native_visible_ms === undefined) {
      probe.native_visible_ms = nativeVisibility.first_visible_at - performance.timeOrigin
      probe.native_show_event_recorded = nativeVisibility.show_event_recorded
    }
    if (probe.pending || probe.latest_content_paint_ms !== null || !nativeVisibility?.visible
      || document.visibilityState !== 'visible') return
    const viewport = document.querySelector('.messages')?.getBoundingClientRect()
    if (viewport && probe.first_visible_assistant_run_id === null) {
      const firstVisible = [...document.querySelectorAll('.turn[data-run] .agent-block .markdown-body')]
        .find(node => {
          const rect = node.getBoundingClientRect()
          return node.textContent?.trim() && rect.bottom > viewport.top && rect.top < viewport.bottom
        })
      if (firstVisible) probe.first_visible_assistant_run_id = firstVisible.closest('.turn[data-run]').dataset.run
    }
    const visible = viewport && [...document.querySelectorAll(`.turn[data-run="${latestId}"] .agent-block .markdown-body`)]
      .some(node => {
        const rect = node.getBoundingClientRect()
        return node.textContent?.trim() && rect.bottom > viewport.top && rect.top < viewport.bottom
      })
    if (!visible) return
    probe.pending = true
    requestAnimationFrame(() => requestAnimationFrame(() => {
      probe.latest_content_paint_ms = performance.now()
      probe.pending = false
    }))
  }
  new MutationObserver(sample).observe(document, { subtree: true, childList: true, characterData: true })
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && probe.window_visible_ms === undefined)
      probe.window_visible_ms = performance.now()
    sample()
  })
  window.addEventListener('yzpt-performance-native-visibility', sample)
  document.addEventListener('scroll', sample, { capture: true, passive: true })
  sample()
}

for (const variant of variants) {
  const config = resolve(dataDirectory, variant, 'settings')
  mkdirSync(resolve(config, 'agentic-home'), { recursive: true })
  mkdirSync(resolve(config, 'bot'), { recursive: true })
  const isolatedDatabase = resolve(config, 'agentic-home/yzpt.db')
  if (!reuseData) copyFileSync(snapshot, isolatedDatabase)
  if (!existsSync(isolatedDatabase)) throw new Error('--reuse-data requires an existing isolated database')
  const beforeDb = new DatabaseSync(isolatedDatabase, { readOnly: true })
  const databaseRevisionBefore = beforeDb.prepare('SELECT version_num FROM alembic_version').get()?.version_num
  beforeDb.close()
  writeFileSync(resolve(config, 'settings.json'), JSON.stringify({ theme: 'light', recent: [],
    agent_web_search: false, preferences: { appearance: { motion: 'system' } } }))
  writeFileSync(resolve(config, 'bot/bot_config.json'), JSON.stringify({
    proactive_enabled: false, heartbeat_enabled: false, wechat_push_enabled: false,
  }))
  if (delegationRows.length && !reuseData) {
    const db = new DatabaseSync(resolve(config, 'bot/bot_state.db'))
    try {
      db.exec(`CREATE TABLE bot_delegation (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
        target_kind TEXT NOT NULL, project_path TEXT, status TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT NOT NULL)`)
      const insert = db.prepare('INSERT INTO bot_delegation VALUES (?, ?, ?, ?, ?, ?, ?)')
      for (const row of delegationRows) {
        const data = JSON.parse(row.data)
        const target = inventory.find(item => resolve(item.source).toLowerCase() === resolve(data.project_path).toLowerCase())
        if (!target) throw new Error('Delegation target requires a captured workspace snapshot')
        // This path is only consulted by the read-only enrichment query; the benchmark never
        // opens a delegation. No original workspace path enters the isolated backend.
        data.project_path = resolve(target.snapshot)
        insert.run(row.id, row.conversation_id, row.target_kind, data.project_path,
          row.status, JSON.stringify(data), row.updated_at)
      }
    } finally { db.close() }
  }
  // Only registered relative artifacts are copied; credentials, channels, schedules and other
  // user settings are never imported. Original workspaces are never opened by this process.
  let copiedArtifacts = 0
  if (original) for (const artifact of artifacts) {
    if (!artifact.path_rel || isAbsolute(artifact.path_rel)) continue
    const from = resolve(original, artifact.path_rel)
    const within = relative(resolve(original), from)
    if (within.startsWith(`..${sep}`) || within === '..' || isAbsolute(within) || !existsSync(from)) continue
    const to = resolve(config, 'agentic-home', within)
    mkdirSync(dirname(to), { recursive: true })
    copyFileSync(from, to)
    copiedArtifacts++
  }
  const sourceRoot = resolve(desktop, 'src') + sep
  const vite = await createServer({ root: desktop, configFile: resolve(desktop, 'vite.config.ts'),
    cacheDir: resolve(desktop, 'node_modules/.vite-performance'),
    server: { host: '127.0.0.1', port, strictPort: true },
    plugins: [{ name: 'performance-startup-probe', enforce: 'pre',
      transform(code, id) {
        if (!traceStartup || id.includes('?') || resolve(id) !== resolve(desktop, 'src/App.vue')) return null
        const opening = '<script setup lang="ts">'
        if (!code.includes(opening)) throw new Error('Startup trace requires the original App SFC')
        const helper = `\nasync function traceStartupStep(label: string, operation: () => unknown) {
          const target = window as unknown as { __performanceStartupStages?: unknown[] }
          const stages = target.__performanceStartupStages ??= []
          const stage = { label, start_ms: performance.now(), end_ms: 0 }
          stages.push(stage)
          try { return await operation() } finally { stage.end_ms = performance.now() }
        }\n`
        let traced = code.replace(opening, opening + helper)
        for (const [label, expression] of [
          ['startup-details', 'Promise.allSettled([startupDetails, appearanceApplied])'],
          ['fonts-ready', 'document.fonts.ready'],
          ['agent-refresh', 'whenAgentRefreshed()'],
          ['workspace-layout', 'workspaceView.value?.prepareStartup(controller.signal)'],
          ['app-layout', code.includes('await afterStartupLayout(controller.signal)')
            ? 'afterStartupLayout(controller.signal)' : 'afterPaint()'],
        ]) {
          if (!traced.includes(`await ${expression}`)) throw new Error(`Missing startup trace point: ${label}`)
          traced = traced.replace(`await ${expression}`, `await traceStartupStep('${label}', () => ${expression})`)
        }
        return traced
      },
      configureServer(server) {
        server.middlewares.use((request, response, next) => {
          if (request.url !== '/__performance_probe.js') return next()
          response.setHeader('Content-Type', 'application/javascript')
          response.end(`(${startupProbe.toString()})(${JSON.stringify(latestRun)})`)
        })
      },
      transformIndexHtml() {
        return [{ tag: 'script', attrs: { src: '/__performance_probe.js' }, injectTo: 'head-prepend' }]
      },
    }, ...(variant === 'baseline' ? [{ name: 'performance-baseline', enforce: 'pre',
      load(id) {
        if (id.includes('?')) return null
        const path = resolve(id)
        if (!path.startsWith(sourceRoot)) return null
        const old = resolve(baseline, 'apps/desktop/src', relative(resolve(desktop, 'src'), path))
        return existsSync(old) && /\.(vue|[cm]?[jt]s|css)$/.test(old) ? readFileSync(old, 'utf8') : null
      },
    }] : [])],
  })
  await vite.listen()
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_')))
  const launchedAt = performance.now()
  const launchedWall = Date.now()
  const app = await electron.launch({ args: [variant === 'baseline' && baselineApp ? resolve(baselineApp) : desktop], env: {
    ...env, ELECTRON_RENDERER_URL: `http://127.0.0.1:${port}`, YZPT_USER_DATA: config,
  } })
  try {
    const isWorkbench = page => { const url = URL.parse(page.url()); return !!url && !url.hash && url.pathname === '/' }
    const page = app.windows().find(isWorkbench) ?? await app.waitForEvent('window', { predicate: isWorkbench, timeout: 120000 })
    const nativeWindow = await app.browserWindow(page)
    await nativeWindow.evaluate(window => {
      const state = window.__performanceVisibility = { first_visible_at: null,
        show_event_recorded: false, initially_visible: window.isVisible(), events: [] }
      const publish = event => {
        const visible = window.isVisible()
        const at = Date.now()
        state.events.push({ event, visible, at })
        if (visible && state.first_visible_at === null) {
          state.first_visible_at = at
          state.show_event_recorded = event === 'show'
        }
        const value = JSON.stringify({ visible, first_visible_at: state.first_visible_at,
          show_event_recorded: state.show_event_recorded })
        void window.webContents.executeJavaScript(`window.__performanceNativeVisibility = ${value};
          window.dispatchEvent(new Event('yzpt-performance-native-visibility'))`).catch(() => {})
      }
      window.on('show', () => publish('show'))
      window.on('hide', () => publish('hide'))
      publish('install')
    })
    await page.evaluate(startupProbe, latestRun)
    let requestCounts = {}
    const startupRequests = []
    const requestPhases = new WeakMap()
    page.on('request', request => {
      const path = new URL(request.url()).pathname
      if (!path.startsWith('/api/')) return
      const name = path.replace(/\/runs\/[^/]+\/(agui|display)$/, '/runs/*/$1')
      requestCounts[name] = (requestCounts[name] ?? 0) + 1
      const phase = { path: name, latest: path.includes(latestRun), start_ms: performance.now() - launchedAt }
      startupRequests.push(phase)
      requestPhases.set(request, phase)
    })
    page.on('response', response => {
      const phase = requestPhases.get(response.request())
      if (phase) phase.headers_ms = performance.now() - launchedAt
    })
    page.on('requestfinished', request => {
      const phase = requestPhases.get(request)
      if (phase) phase.finished_ms = performance.now() - launchedAt
    })
    page.setDefaultTimeout(timeout)
    await page.waitForSelector('.conversation')
    await page.evaluate(async () => {
      const { useAgent } = await import('/src/stores/agent.ts')
      window.__performanceAgent = useAgent()
      window.__performanceLongTasks = []
      new PerformanceObserver(list => {
        window.__performanceLongTasks.push(...list.getEntries().map(entry => ({ start: entry.startTime, duration: entry.duration })))
      }).observe({ type: 'longtask', buffered: false })
    })
    const waitForTranscript = () => page.waitForFunction(expected => {
      const agent = window.__performanceAgent
      return agent.conversationId === 'bot-main' && agent.turns.length > 0 && agent.turns.every(run => {
        const value = agent.transcripts.get(run.id)
        return value && value.cursor >= (expected[run.id] ?? Number.MAX_SAFE_INTEGER)
      })
    }, cursors, { timeout })
    const observeHistory = async () => {
      await page.waitForFunction(() => window.__performanceStartup.latest_content_paint_ms !== null, null, { timeout })
      await page.waitForTimeout(idleObservation)
      const idle = await page.evaluate(expected => {
        const agent = window.__performanceAgent
        return {
          at_ms: performance.now(),
          loaded_ids: agent.turns.filter(run => agent.transcripts.get(run.id)?.cursor >= (expected[run.id] ?? Number.MAX_SAFE_INTEGER)).map(run => run.id),
          dom_ids: [...document.querySelectorAll('.messages .turn[data-run]')].map(node => node.dataset.run),
          dom_nodes: document.querySelectorAll('.messages *').length,
          latest: agent.transcripts.get(agent.turns.at(-1)?.id),
        }
      }, cursors)
      idle.requests = { ...requestCounts }
      const started = performance.now()
      let scrolls = 0
      if (variant === 'optimized') {
        const scroller = page.locator('.messages')
        const loaded = () => page.evaluate(expected => {
          const agent = window.__performanceAgent
          return agent.turns.filter(run => agent.transcripts.get(run.id)?.cursor >= (expected[run.id] ?? Number.MAX_SAFE_INTEGER)).length
        }, cursors)
        const total = await page.evaluate(() => window.__performanceAgent.turns.length)
        while (await loaded() < total) {
          if (performance.now() - started > timeout) throw new Error('Upward scrolling did not load the complete history')
          const before = await loaded()
          await scroller.hover()
          await page.mouse.wheel(0, -10000)
          await scroller.evaluate(node => node.scrollTo({ top: 0, behavior: 'instant' }))
          scrolls++
          await page.waitForFunction(({ expected, before }) => {
            const agent = window.__performanceAgent
            return agent.turns.filter(run => agent.transcripts.get(run.id)?.cursor >= (expected[run.id] ?? Number.MAX_SAFE_INTEGER)).length > before
          }, { expected: cursors, before }, { timeout: 30000 })
        }
      }
      await waitForTranscript()
      const allLoadedMs = performance.now() - started
      const payload = await page.evaluate(() => {
        const agent = window.__performanceAgent
        return agent.turns.map(run => agent.transcripts.get(run.id))
      })
      const jump = page.locator('.jump-latest')
      if (await jump.count()) await jump.click()
      await page.evaluate(async () => { await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame) })
      return { idle, all_loaded_after_observation_ms: allLoadedMs, explicit_upward_scrolls: scrolls, payload }
    }
    // Observe the application's natural initial selection. Reopening here would replay a
    // terminal run twice and contaminate cold-start timing with a second user action.
    await page.waitForFunction(expected => {
      const agent = window.__performanceAgent
      const latest = agent.turns.at(-1)
      return window.__performanceNativeVisibility?.visible && latest
        && agent.transcripts.get(latest.id)?.cursor >= (expected[latest.id] ?? Number.MAX_SAFE_INTEGER)
    }, cursors, { timeout })
    // Cursor completion plus two frames is separate from the viewport-visible content probe.
    // In particular, the baseline can finish replay while the latest turn is still off-screen.
    const startupLatestComplete = await page.evaluate(async () => {
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
      return performance.now()
    })
    const startupHistory = await observeHistory()
    const startup = await page.evaluate(async () => {
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
      const paintedAt = performance.now()
      const agent = window.__performanceAgent
      const transcript = JSON.stringify(agent.turns.map(run => agent.transcripts.get(run.id)))
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(transcript))
      const assets = performance.getEntriesByType('resource').filter(entry => /\/(src|node_modules)\//.test(entry.name))
      return { ...window.__performanceStartup, full_history_loaded_sample_ms: paintedAt,
        turns: agent.turns.length,
        blocks: agent.turns.reduce((sum, run) => sum + agent.transcripts.get(run.id).blocks.length, 0),
        invalid_events: agent.turns.reduce((sum, run) => sum + agent.transcripts.get(run.id).invalidEvents, 0),
        dom_turns: document.querySelectorAll('.messages .turn[data-run]').length,
        dom_nodes: document.querySelectorAll('.messages *').length,
        rendered_text_chars: document.querySelector('.messages')?.textContent?.length ?? 0,
        output_sha256: [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join(''),
        long_tasks: window.__performanceLongTasks,
        readiness_stages: window.__performanceStartupStages ?? [],
        asset_requests: assets.length,
        assets: assets
          .map(entry => ({ path: new URL(entry.name).pathname, start_ms: entry.startTime, duration_ms: entry.duration, end_ms: entry.responseEnd }))
          .sort((a, b) => b.end_ms - a.end_ms).slice(0, 15),
        composer_enabled: !!document.querySelector('.conversation textarea:not([disabled])') }
    })
    startup.latest_complete_paint_ms = startupLatestComplete
    startup.launch_to_latest_complete_ms = startup.navigation_origin + startupLatestComplete - launchedWall
    startup.launch_to_full_history_loaded_sample_ms = startup.navigation_origin + startup.full_history_loaded_sample_ms - launchedWall
    startup.mount_to_latest_complete_ms = startupLatestComplete - startup.mounted_ms
    startup.mount_to_full_history_loaded_sample_ms = startup.full_history_loaded_sample_ms - startup.mounted_ms
    if (startup.latest_content_paint_ms !== null)
      startup.launch_to_latest_content_ms = startup.navigation_origin + startup.latest_content_paint_ms - launchedWall
    startup.requests = startupRequests.slice()
    startup.native_window = await nativeWindow.evaluate(window => window.__performanceVisibility)
    const { payload: startupPayload, ...startupHistoryStats } = startupHistory
    startup.history = startupHistoryStats
    writeFileSync(resolve(directory, `${variant}-startup-transcripts.json`), JSON.stringify(startupPayload))
    const samples = []
    const variantResult = { variant, copied_artifacts: copiedArtifacts,
      database_revision_before: databaseRevisionBefore, startup, samples, completed: false }
    report.variants.push(variantResult)
    writeFileSync(resolve(directory, 'results.json'), JSON.stringify(report, null, 2) + '\n')
    for (let index = 0; index < rounds; index++) {
      requestCounts = {}
      await page.evaluate(async () => {
        const agent = window.__performanceAgent
        await agent.openConversation('')
        agent.transcripts.clear()
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
        window.__performanceLongTasks = []
        window.__performanceStartup.latest_content_paint_ms = null
        window.__performanceStartup.first_visible_assistant_run_id = null
        window.__performanceStartup.initial_mounted_turn_ids = null
        window.__performanceStarted = performance.now()
        await agent.openBot()
      })
      await page.waitForFunction(expected => {
        const agent = window.__performanceAgent
        const latest = agent.turns.at(-1)
        return window.__performanceNativeVisibility?.visible && latest
          && agent.transcripts.get(latest.id)?.cursor >= (expected[latest.id] ?? Number.MAX_SAFE_INTEGER)
      }, cursors, { timeout })
      // This legacy field name records replay completion, not a viewport visibility guarantee.
      const latestPaint = await page.evaluate(async () => {
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
        return performance.now() - window.__performanceStarted
      })
      const history = await observeHistory()
      const result = await page.evaluate(async () => {
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
        const elapsed = performance.now() - window.__performanceStarted
        const agent = window.__performanceAgent
        const transcript = JSON.stringify(agent.turns.map(run => agent.transcripts.get(run.id)))
        const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(transcript))
        const tasks = window.__performanceLongTasks.filter(item => item.start >= window.__performanceStarted)
        const latest = document.querySelectorAll(`.turn[data-run="${agent.turns.at(-1)?.id}"] .agent-block .markdown-body`)
        const host = document.querySelector('.messages')
        const viewport = host?.getBoundingClientRect()
        return { ms: elapsed, turns: agent.turns.length,
          first_visible_assistant_run_id: window.__performanceStartup.first_visible_assistant_run_id,
          initial_mounted_turn_ids: window.__performanceStartup.initial_mounted_turn_ids,
          first_visible_content_ms: window.__performanceStartup.latest_content_paint_ms === null ? null
            : window.__performanceStartup.latest_content_paint_ms - window.__performanceStarted,
          latest_in_viewport: !!viewport && [...latest].some(node => {
            const rect = node.getBoundingClientRect()
            return !!node.textContent?.trim() && rect.bottom > viewport.top && rect.top < viewport.bottom
          }),
          scroll_gap: host ? host.scrollHeight - host.scrollTop - host.clientHeight : null,
          blocks: agent.turns.reduce((sum, run) => sum + agent.transcripts.get(run.id).blocks.length, 0),
          invalid_events: agent.turns.reduce((sum, run) => sum + agent.transcripts.get(run.id).invalidEvents, 0),
          dom_turns: document.querySelectorAll('.messages .turn[data-run]').length,
          dom_nodes: document.querySelectorAll('.messages *').length,
          rendered_text_chars: document.querySelector('.messages')?.textContent?.length ?? 0,
          longest_task_ms: Math.max(0, ...tasks.map(item => item.duration)),
          long_task_total_ms: tasks.reduce((sum, item) => sum + item.duration, 0),
          output_sha256: [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join(''),
        }
      })
      result.latest_turn_paint_ms = latestPaint
      result.requests = { ...requestCounts }
      const { payload, ...historyStats } = history
      result.history = historyStats
      writeFileSync(resolve(directory, `${variant}-warm-${index + 1}-transcripts.json`), JSON.stringify(payload))
      samples.push(result)
      writeFileSync(resolve(directory, 'results.json'), JSON.stringify(report, null, 2) + '\n')
      console.log(JSON.stringify({ variant, round: index + 1, ...result }))
    }
    await page.screenshot({ path: resolve(directory, `${variant}.png`) })
    const sorted = samples.map(item => item.first_visible_content_ms).sort((a, b) => a - b)
    Object.assign(variantResult, { completed: true,
      warm_latest_visible_median_ms: sorted[Math.floor(sorted.length / 2)],
      warm_latest_visible_min_ms: sorted[0],
      warm_latest_visible_p95_ms: sorted[Math.ceil(sorted.length * 0.95) - 1] })
    writeFileSync(resolve(directory, 'results.json'), JSON.stringify(report, null, 2) + '\n')
  } catch (error) {
    const failedPage = app.windows().find(page => {
      const url = URL.parse(page.url())
      return !!url && !url.hash && url.pathname === '/'
    })
    if (failedPage) {
      await failedPage.screenshot({ path: resolve(directory, `${variant}-failure.png`) }).catch(() => {})
      const state = await failedPage.evaluate(() => ({
        probe: window.__performanceStartup,
        conversation: window.__performanceAgent?.conversationId,
        turns: window.__performanceAgent?.turns.map(run => ({ id: run.id,
          cursor: window.__performanceAgent.transcripts.get(run.id)?.cursor })),
        mounted: [...document.querySelectorAll('.messages .turn[data-run]')].map(node => node.dataset.run),
        scroll: document.querySelector('.messages') && {
          top: document.querySelector('.messages').scrollTop,
          height: document.querySelector('.messages').scrollHeight,
          viewport: document.querySelector('.messages').clientHeight,
        },
      })).catch(() => null)
      writeFileSync(resolve(directory, `${variant}-failure.json`), JSON.stringify({ error: String(error), state }, null, 2))
    }
    throw error
  } finally {
    await app.close()
    await vite.close()
  }
}
if (report.variants.length === 2) {
  if (rounds > 0) report.warm_latest_visible_speedup =
    report.variants.find(item => item.variant === 'baseline').warm_latest_visible_median_ms
    / report.variants.find(item => item.variant === 'optimized').warm_latest_visible_median_ms
  report.equivalent = new Set(report.variants.flatMap(item => [item.startup.output_sha256,
    ...item.samples.map(sample => sample.output_sha256)])).size === 1
}
writeFileSync(resolve(directory, 'results.json'), JSON.stringify(report, null, 2) + '\n')
console.log(`Saved UI results to ${directory}`)
