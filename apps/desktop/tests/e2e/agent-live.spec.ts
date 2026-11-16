import { test, expect, _electron as electron } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdir, writeFile } from 'node:fs/promises'
import { join, resolve, isAbsolute } from 'node:path'
import type { components } from '../../src/api/schema'

const configSource = process.env.YZPT_LIVE_MODEL_CONFIG
const workspaceSource = process.env.YZPT_LIVE_WORKSPACE

// Executed only after the explicit live gate. Python copies DPAPI ciphertext without
// decrypting it; the provider credential is read only by the actual backend process.
const prepareScript = String.raw`
import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from app.agent.credentials import credential_path
from app.agent.models import AgentModelConfig
from app.core import Settings

def fingerprint(directory):
    database = directory / "yzpt.db"
    digest = hashlib.sha256()
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        for table, query in (
            ("entity", "SELECT * FROM entity WHERE kind IN ('project','experiment','observation','sensor','field','dataset') ORDER BY id"),
            ("plot", "SELECT * FROM plot ORDER BY id"),
        ):
            digest.update(table.encode("utf-8"))
            for row in connection.execute(query):
                digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return digest.hexdigest()

try:
    action = sys.argv[1]
    source = Path(sys.argv[2]).resolve()
    target = Path(sys.argv[3]).resolve()
    if action == "verify":
        print(json.dumps({"source": fingerprint(source), "isolated": fingerprint(target)}))
        raise SystemExit(0)
    source_config = Path(sys.argv[4]).resolve()
    target_config = Path(sys.argv[5]).resolve()
    if source == target or source_config == target_config:
        raise ValueError("isolation required")
    values = json.loads((source_config / "settings.json").read_text("utf-8"))
    config = AgentModelConfig.model_validate(values.get("agent_model", {}))
    if not config.credential_ref.startswith("windows:"):
        raise ValueError("DPAPI reference required")
    if config.model_id != "MiniMax-M3.1-Flash" or config.base_url != "https://api.minimax.cn/v1":
        raise ValueError("unexpected live provider")
    config.max_requests = min(config.max_requests, 8)
    config.max_tool_calls = min(config.max_tool_calls, 16)
    config.max_runtime_seconds = min(config.max_runtime_seconds, 180)
    config.request_timeout = min(config.request_timeout, 60)
    source_credential = credential_path(Settings(source_config), config.credential_ref)
    if not source_credential.is_file():
        raise ValueError("protected credential missing")
    target.mkdir(parents=True, exist_ok=False)
    for name in ("rasters", "vectors", "plots", "pointclouds", "tables", "results", "reports", "thumbnails", "cache"):
        (target / name).mkdir()
    with sqlite3.connect((source / "yzpt.db").as_uri() + "?mode=ro", uri=True) as original:
        with sqlite3.connect(target / "yzpt.db") as isolated:
            original.backup(isolated)
            # Presentation-only state is removed in the isolated copy, so missing GB
            # raster files are not opened merely by restoring the application's view.
            isolated.execute("DELETE FROM entity WHERE kind='view_state'")
    target_settings = Settings(target_config)
    protected_target = credential_path(target_settings, config.credential_ref)
    protected_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source_credential, protected_target)
    target_settings.write({
        "theme": "light", "recent": [str(target)], "last_workspace": str(target),
        "agent_model": config.model_dump(mode="json"), "agent_read_only": True,
        "agent_mcp_connections": [],
    })
    before = fingerprint(source)
    if fingerprint(target) != before:
        raise ValueError("business metadata snapshot mismatch")
    print(json.dumps({"business_sha256": before, "model_id": config.model_id,
                      "max_requests": config.max_requests, "max_runtime_seconds": config.max_runtime_seconds,
                      "metadata_only": True, "credential_storage": "Windows DPAPI"}))
except SystemExit:
    raise
except Exception:
    print("Live acceptance preparation or metadata verification failed", file=sys.stderr)
    raise SystemExit(1)
`

function executionEnvironment() {
  const values: Record<string, string> = {}
  for (const name of [
    'SystemRoot',
    'WINDIR',
    'COMSPEC',
    'SystemDrive',
    'TEMP',
    'TMP',
    'USERPROFILE',
    'APPDATA',
    'LOCALAPPDATA',
    'PROGRAMDATA',
    'PATH',
    'PATHEXT',
    'PROCESSOR_ARCHITECTURE',
    'NUMBER_OF_PROCESSORS',
    'HTTP_PROXY',
    'HTTPS_PROXY',
    'ALL_PROXY',
    'NO_PROXY',
    'SSL_CERT_FILE',
    'SSL_CERT_DIR',
    'REQUESTS_CA_BUNDLE',
    'CURL_CA_BUNDLE',
  ]) {
    const actual = Object.keys(process.env).find((key) => key.toLowerCase() === name.toLowerCase())
    if (actual && process.env[actual]) values[actual] = process.env[actual]!
  }
  return { ...values, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
}

test('live MiniMax → saved observation metadata → Vue increments and read-only replay', async () => {
  test.skip(
    !configSource || !workspaceSource,
    'Explicit YZPT_LIVE_MODEL_CONFIG and YZPT_LIVE_WORKSPACE are required',
  )
  test.setTimeout(240000)
  if (!isAbsolute(configSource!) || !isAbsolute(workspaceSource!))
    throw new Error('Live paths must be absolute')
  const runDirectory = resolve(`../../artifacts/live-agent-ui/${Date.now()}`)
  const isolatedWorkspace = join(runDirectory, '中文 只读项目')
  const isolatedConfig = join(runDirectory, 'user-data')
  await mkdir(runDirectory, { recursive: true })
  const python = resolve('../../backend/.venv/Scripts/python.exe')
  const native = (args: string[]) =>
    JSON.parse(
      execFileSync(python, ['-', ...args], {
        cwd: resolve('../../backend'),
        input: prepareScript,
        encoding: 'utf8',
        env: executionEnvironment(),
        windowsHide: true,
      }),
    ) as Record<string, unknown>
  const preparation = native([
    'prepare',
    workspaceSource!,
    isolatedWorkspace,
    configSource!,
    isolatedConfig,
  ])
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...executionEnvironment(),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: isolatedConfig,
      YZPT_AGENT_READ_ONLY: '1',
    },
  })
  const page = await app.firstWindow()
  const errors: string[] = []
  const evidence: Record<string, unknown> = {
    preparation,
    isolated_workspace: isolatedWorkspace,
    started_at: new Date().toISOString(),
    passed: false,
  }
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setSize(1600, 960))
    await expect(page.locator('.conversation')).toBeVisible({ timeout: 30000 })
    const connection = await page.evaluate(() => window.yzpt.backend())
    const get = async <T>(path: string): Promise<T> => {
      const response = await fetch(connection.baseUrl + path, {
        headers: { Authorization: `Bearer ${connection.token}` },
      })
      expect(response.ok).toBe(true)
      return response.json() as Promise<T>
    }
    const configured = await get<components['schemas']['AgentConfigView']>('/api/v1/agent/config')
    expect(configured.configured).toBe(true)
    expect(configured.credential_available).toBe(true)
    expect(configured.config.model_id).toBe('MiniMax-M3.1-Flash')
    expect(configured.config.max_requests).toBeLessThanOrEqual(8)
    expect(configured.config.max_runtime_seconds).toBeLessThanOrEqual(180)
    const observations = await get<components['schemas']['Record'][]>('/api/v1/observations')
    const statistics = await get<components['schemas']['ObservationStats'][]>(
      '/api/v1/observation-stats',
    )
    const observation =
      observations.find((item) =>
        statistics.some((stat) => stat.observation_id === item.id && stat.rasters > 0),
      ) || observations[0]
    expect(observation).toBeDefined()
    const datasets = await get<components['schemas']['Record'][]>(
      `/api/v1/datasets?observation_id=${encodeURIComponent(observation.id)}`,
    )
    await page.evaluate(async (id) => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().switchObservation(id)
    }, observation.id)
    const baseline = await get<components['schemas']['AgentSnapshot']>('/api/v1/agent/snapshot')
    await page.evaluate(() => {
      const samples: { at: number; length: number; chinese: boolean }[] = []
      ;(window as any).__liveTextSamples = samples
      new MutationObserver(() => {
        const text = [...document.querySelectorAll('.agent-message.assistant .message-text')]
          .map((element) => element.textContent || '')
          .join('')
        if (text.length && samples.at(-1)?.length !== text.length)
          samples.push({
            at: performance.now(),
            length: text.length,
            chinese: /[\u3400-\u9fff]/.test(text),
          })
      }).observe(document.querySelector('.conversation')!, {
        childList: true,
        characterData: true,
        subtree: true,
      })
    })
    let submitted = 0
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url().endsWith('/agent/runs')) submitted++
    })
    const created = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' && response.url().endsWith('/agent/runs'),
    )
    await page
      .getByRole('textbox', { name: '任务目标', exact: true })
      .fill(
        `只读核对当前已绑定观测（ID：${observation.id}）的已保存元信息。先读取真实观测数据，再用中文简述观测名称、ID、数据集数量及可查到的波段或坐标系限制。只引用工具返回；不读取栅格像元，不执行代码、预处理、训练、MCP或子任务，不修改业务数据，不猜测缺失值。元信息核对不代表农业准确率验证。`,
      )
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const run = (await (await created).json()) as components['schemas']['AgentRunView']
    evidence.run_id = run.id
    let finished: components['schemas']['AgentRunView'] = run
    await expect
      .poll(
        async () => {
          finished = await get<components['schemas']['AgentRunView']>(
            `/api/v1/agent/runs/${run.id}`,
          )
          return finished.status
        },
        { timeout: 190000, intervals: [500, 1000] },
      )
      .not.toMatch(/^(queued|running|waiting_job)$/)
    evidence.status = finished.status
    evidence.usage = finished.usage
    evidence.error_code = finished.error_code || null
    evidence.vue_text_samples = await page.evaluate(() => (window as any).__liveTextSamples)
    expect(finished.status).toBe('completed')
    await expect(page.locator('.generation-status')).toHaveCount(0)
    await expect(
      page.locator('.tool-activity[data-tool="read_observation"] > summary').first(),
    ).toBeVisible()
    const samples = await page.evaluate(
      () => (window as any).__liveTextSamples as { at: number; length: number; chinese: boolean }[],
    )
    evidence.vue_text_samples = samples
    expect(samples.filter((sample) => sample.length > 0).length).toBeGreaterThanOrEqual(2)
    expect(samples.some((sample) => sample.chinese)).toBe(true)
    const answer = await page.locator('.agent-message.assistant .message-text').allTextContents()
    expect(answer.join('')).toMatch(/[\u3400-\u9fff]/)
    expect(answer.join('')).toContain(observation.name)
    let cursor = 0
    const events: components['schemas']['AgentEventView'][] = []
    while (true) {
      const batch = await get<components['schemas']['AgentEventView'][]>(
        `/api/v1/agent/runs/${run.id}/events?after=${cursor}`,
      )
      if (!batch.length) break
      events.push(...batch)
      cursor = batch[batch.length - 1].event_id
    }
    const allowed = new Set([
      'read_workspace_context',
      'read_observation',
      'discover_capabilities',
      'write_plan',
      'read_plan',
    ])
    const chunks = events.filter((event) => event.type === 'ui.chunk').map((event) => event.payload)
    const calls = chunks.filter((chunk) => chunk.type === 'tool-input-available')
    expect(calls.length).toBeGreaterThan(0)
    const metadataSkills = new Set(['observation-inspection', 'quality-review'])
    expect(
      calls.every((call) => {
        if (allowed.has(String(call.toolName))) return true
        const input = call.input as Record<string, unknown> | undefined
        return call.toolName === 'load_capability' && metadataSkills.has(String(input?.id))
      }),
    ).toBe(true)
    const observationCall = calls.find((call) => call.toolName === 'read_observation')
    expect(observationCall).toBeDefined()
    const output = chunks.find(
      (chunk) =>
        chunk.type === 'tool-output-available' && chunk.toolCallId === observationCall?.toolCallId,
    )?.output
    expect(output).toMatchObject({
      id: observation.id,
      name: observation.name,
      dataset_count: datasets.length,
    })
    expect(chunks.some((chunk) => String(chunk.type).startsWith('reasoning'))).toBe(false)
    expect(Number(finished.usage?.requests)).toBeGreaterThan(0)
    expect(Number(finished.usage?.requests)).toBeLessThanOrEqual(8)
    evidence.tool_names = calls.map((call) => call.toolName)
    evidence.tool_metadata_verified = true
    evidence.public_reasoning_chunks = 0
    const beforeReplay = await get<components['schemas']['AgentSnapshot']>('/api/v1/agent/snapshot')
    expect(beforeReplay.runs.length).toBe(baseline.runs.length + 1)
    expect(beforeReplay.jobs.length).toBe(baseline.jobs.length)
    expect(beforeReplay.artifacts?.length).toBe(baseline.artifacts?.length)
    await page.reload()
    await expect(page.locator('.agent-history .run-entry').first()).toBeVisible()
    await page.locator('.agent-history .run-entry').first().click()
    await expect
      .poll(async () =>
        (await page.locator('.agent-message.assistant .message-text').allTextContents()).join(''),
      )
      .toBe(answer.join(''))
    const replayed = await get<components['schemas']['AgentRunView']>(
      `/api/v1/agent/runs/${run.id}`,
    )
    expect(replayed.usage).toEqual(finished.usage)
    expect(replayed.finished_at).toBe(finished.finished_at)
    expect(submitted).toBe(1)
    expect(
      (await get<components['schemas']['AgentSnapshot']>('/api/v1/agent/snapshot')).runs
        .map((item) => item.id)
        .sort(),
    ).toEqual(beforeReplay.runs.map((item) => item.id).sort())
    evidence.replay_without_new_run_or_model_request = true
    for (const [width, height] of [
      [1366, 768],
      [1920, 1080],
    ]) {
      await app.evaluate(
        ({ BrowserWindow }, dimensions) =>
          BrowserWindow.getAllWindows()[0].setSize(dimensions[0], dimensions[1]),
        [width, height],
      )
      for (const theme of ['light', 'dark']) {
        if ((await page.locator('html').getAttribute('data-theme')) !== theme)
          await page.locator('.titlebar-button').click()
        await page.waitForTimeout(200)
        await page.screenshot({ path: join(runDirectory, `live-${width}-${theme}.png`) })
      }
    }
    expect(errors).toEqual([])
    evidence.passed = true
  } finally {
    if (evidence.passed !== true && !page.isClosed())
      await page.screenshot({ path: join(runDirectory, 'live-failed.png') }).catch(() => undefined)
    await app.close()
    const fingerprints = native(['verify', workspaceSource!, isolatedWorkspace])
    evidence.metadata_fingerprints = fingerprints
    evidence.business_metadata_unchanged =
      fingerprints.source === preparation.business_sha256 &&
      fingerprints.isolated === preparation.business_sha256
    evidence.passed =
      evidence.passed === true &&
      evidence.business_metadata_unchanged === true &&
      errors.length === 0
    evidence.completed_at = new Date().toISOString()
    evidence.page_errors = errors
    await writeFile(join(runDirectory, 'report.json'), JSON.stringify(evidence, null, 2))
    expect(fingerprints.source).toBe(preparation.business_sha256)
    expect(fingerprints.isolated).toBe(preparation.business_sha256)
  }
})
