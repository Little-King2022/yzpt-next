import { expect, test, _electron as electron } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { serveRecommendations } from './recommendationFixture'
import { workbenchWindow } from './workbench-window'

const correctionTools = {
  geometric: 'correct_geometry',
  registration: 'register_raster',
  radiometric: 'calibrate_raster',
  atmospheric: 'correct_atmosphere',
} as const
interface Operation {
  tool: keyof typeof correctionTools
  name: string
  inputs: { dataset_id: string }[]
  [key: string]: unknown
}

test('Agentic submits four corrections and Classic opens the exact published rasters', async () => {
  test.setTimeout(240_000)
  const folder = await mkdtemp(join(tmpdir(), 'yzpt-correction-agent-'))
  const python = resolve(
    process.platform === 'win32'
      ? '../../backend/.venv/Scripts/python.exe'
      : '../../backend/.venv/bin/python',
  )
  const fixture = JSON.parse(
    execFileSync(
      python,
      [resolve('../../backend/tests/create_presentation_fixture.py'), folder, '--workflow-context'],
      {
        env: { ...process.env, PYTHONPATH: resolve('../../backend'), PYTHONUTF8: '1' },
        encoding: 'utf8',
      },
    ),
  ) as { settings: string; observations: { id: string; rgb: string }[] }
  const [source, reference] = fixture.observations
  let operation: Operation | undefined
  // Only the local model's tool selection is controlled. The Harness, worker, database and UI run normally.
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(chunks).toString())
    if (serveRecommendations(body, res)) return
    if (!body.stream) {
      res.writeHead(200, { 'content-type': 'application/json' }).end(
        JSON.stringify({
          id: 'name',
          object: 'chat.completion',
          created: 1,
          model: 'fixture',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: '影像校正' },
              finish_reason: 'stop',
            },
          ],
        }),
      )
      return
    }
    const messages = body.messages as { role: string; content: unknown; tool_call_id?: string }[]
    const call = (id: string, name: string, args: unknown) => ({
      role: 'assistant',
      tool_calls: [
        { index: 0, id, type: 'function', function: { name, arguments: JSON.stringify(args) } },
      ],
    })
    const last = (id: string) =>
      [...messages].reverse().find((m) => m.role === 'tool' && m.tool_call_id === id)
    let delta
    if (
      !operation ||
      !messages.some(
        (m) => m.role === 'user' && JSON.stringify(m.content).includes(operation!.name),
      )
    ) {
      delta = { role: 'assistant', content: '需要校正参数' }
    } else if (
      !body.tools.some(
        (t: { function: { name: string } }) => t.function.name === correctionTools[operation!.tool],
      )
    ) {
      delta = call('load-compute', 'load_capability', { id: 'domain_compute' })
    } else if (!last('read-header')) {
      delta = call('read-header', 'read_calibration_header', {
        dataset_id: operation.inputs[0].dataset_id,
      })
    } else if (operation.tool === 'registration' && !last('read-reference')) {
      delta = call('read-reference', 'read_calibration_header', {
        dataset_id: operation.inputs[1].dataset_id,
      })
    } else if (!last('submit-correction')) {
      const { tool, inputs, method, ...parameters } = operation
      const readRevision = (id: string) => {
        const raw = last(id)?.content
        const text = typeof raw === 'string' ? raw : JSON.stringify(raw)
        return text?.match(/"revision"\s*:\s*"([^"]+)"/)?.[1]
      }
      delta = call('submit-correction', correctionTools[tool], {
        ...parameters,
        dataset_id: inputs[0].dataset_id,
        source_revision: readRevision('read-header'),
        ...(tool === 'geometric' ? {} : { method }),
        ...(tool === 'registration'
          ? {
              reference_dataset_id: inputs[1].dataset_id,
              reference_revision: readRevision('read-reference'),
            }
          : {}),
      })
    } else {
      const result = String(last('submit-correction')!.content)
      delta = {
        role: 'assistant',
        content: result.includes('"id"') ? operation.name + '已提交' : '提交失败 ' + result,
      }
    }
    const sse = (part: object, finish: string | null = null) =>
      'data: ' +
      JSON.stringify({
        id: 'fixture',
        object: 'chat.completion.chunk',
        created: 1,
        model: 'fixture',
        choices: [{ index: 0, delta: part, finish_reason: finish }],
      }) +
      '\n\n'
    res
      .writeHead(200, { 'content-type': 'text/event-stream' })
      .end(sse(delta) + sse({}, 'tool_calls' in delta ? 'tool_calls' : 'stop') + 'data: [DONE]\n\n')
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([k]) => !k.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:' + (process.env.YZPT_E2E_PORT || 5173),
      YZPT_USER_DATA: fixture.settings,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.startup')).toHaveCount(0)
    const connection = await page.evaluate(() => window.yzpt.backend())
    const rest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(connection.baseUrl + '/api/v1' + path, {
        method,
        headers: {
          Authorization: 'Bearer ' + connection.token,
          'Content-Type': 'application/json',
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      })
      expect(response.ok, path).toBe(true)
      return response.json()
    }
    const { port } = server.address() as { port: number }
    await rest('/agent/profiles', 'PUT', {
      active_profile_id: 'fixture',
      profiles: [
        {
          id: 'fixture',
          name: '受控模型',
          provider: 'openai-compatible',
          base_url: 'http://127.0.0.1:' + port + '/v1',
          selected_model_id: 'fixture',
          models: [{ model_id: 'fixture' }],
        },
      ],
    })
    await page.reload()
    const modes = page.getByRole('group', { name: '工作模式' })
    const classic = modes.getByRole('button', { name: 'Classic', exact: true })
    await classic.click()
    await page.locator('.explorer [data-sort-id="' + source.id + '"] .observation-row').click()
    await modes.getByRole('button', { name: 'Agentic', exact: true }).click()
    const points = [
      [500002, 3299998],
      [500038, 3299998],
      [500002, 3299962],
      [500038, 3299962],
    ].map(([x, y], i) => ({ id: String(i + 1), src_x: x, src_y: y, dst_x: x + 1, dst_y: y }))
    const original = [{ dataset_id: source.rgb }]
    const operations: Operation[] = [
      {
        tool: 'geometric',
        name: '几何校正验收',
        inputs: original,
        method: 'affine',
        crs: 'EPSG:32650',
        points,
      },
      {
        tool: 'registration',
        name: '跨期配准验收',
        inputs: [...original, { dataset_id: reference.rgb }],
        method: 'affine',
        points,
      },
      {
        tool: 'radiometric',
        name: '逐波段定标验收',
        inputs: original,
        method: 'gain_offset',
        gains: [0.001, 0.001, 0.001],
        offsets: [0, 0, 0],
        output_quantity: 'toa_reflectance',
      },
      {
        tool: 'atmospheric',
        name: '暗目标校正验收',
        inputs: [],
        method: 'dos1',
        input_quantity: 'toa_reflectance',
      },
    ]
    const outputs = new Map<string, string>()
    for (const candidate of operations)
      await test.step(candidate.name, async () => {
        operation = candidate
        if (candidate.tool === 'atmospheric')
          candidate.inputs = [{ dataset_id: outputs.get('radiometric')! }]
        await page.getByRole('button', { name: '新任务', exact: true }).first().click()
        const composer = page.locator('.composer textarea')
        const prompt =
          '提交' + candidate.name + '，先读取波段信息，按这些参数处理。' + JSON.stringify(candidate)
        await composer.fill(prompt)
        await page.getByRole('button', { name: '发送', exact: true }).click()
        // JSON writes may use Electron IPC, so verify the durable Run through the backend.
        const submitted = async () =>
          (await rest('/agent/runs')).find((r: { prompt: string }) => r.prompt === prompt)
        await expect
          .poll(async () => (await submitted())?.status, { timeout: 45_000 })
          .toBe('completed')
        const run = await submitted()
        const tasks = await rest('/agent/runs/' + run.id + '/tasks')
        expect(
          tasks
            .filter((t: { status: string }) => t.status === 'succeeded')
            .map((t: { tool_name: string }) => t.tool_name),
        ).toEqual(
          expect.arrayContaining(['read_calibration_header', correctionTools[candidate.tool]]),
        )
        const events: {
          type: string
          payload: { toolCallId?: string; toolName?: string; input?: Record<string, unknown> }
        }[] = await rest('/agent/runs/' + run.id + '/events')
        const start = events.find(
          (event) =>
            event.type === 'tool.started' &&
            event.payload.toolName === correctionTools[candidate.tool],
        )
        const datasetRecords = await rest('/datasets')
        const revision = (id: string) =>
          datasetRecords.find((d: { id: string }) => d.id === id).updated_at
        expect(start?.payload.input).toMatchObject({
          dataset_id: candidate.inputs[0].dataset_id,
          source_revision: revision(candidate.inputs[0].dataset_id),
          ...(candidate.tool === 'registration'
            ? { reference_revision: revision(reference.rgb) }
            : {}),
        })
        expect(
          events.some(
            (event) =>
              event.type === 'tool.finished' &&
              event.payload.toolCallId === start?.payload.toolCallId,
          ),
        ).toBe(true)
        const jobs = (await rest('/jobs')).filter(
          (job: { owner_run_id: string }) => job.owner_run_id === run.id,
        )
        expect(jobs, candidate.name).toHaveLength(1)
        const readJob = async () =>
          (await rest('/jobs')).find((item: { id: string }) => item.id === jobs[0].id)
        await expect
          .poll(async () => (await readJob()).state, { timeout: 60_000 })
          .toMatch(/^(succeeded|failed)$/)
        const job = await readJob()
        expect(job.state, JSON.stringify(job.result?.items)).toBe('succeeded')
        expect(job.result.dataset_ids).toHaveLength(1)
        const id = job.result.dataset_ids[0]
        const dataset = (await rest('/datasets')).find((d: { id: string }) => d.id === id)
        expect(dataset.parent_id).toBe(source.id)
        expect(dataset.name).toBe(candidate.name)
        expect(dataset.data.meta.provenance).toMatchObject({
          tool: candidate.tool,
          job_id: job.id,
          inputs: candidate.inputs.map((i) => i.dataset_id),
          diagnostics: { method: candidate.method },
        })
        outputs.set(candidate.tool, id)
      })
    await classic.click()
    for (const candidate of operations) {
      const layer = page.locator(
        '.explorer .layer-row[data-sort-id="' + outputs.get(candidate.tool) + '"]',
      )
      await expect(layer).toContainText(candidate.name)
      await layer.dblclick()
      await expect(layer).toHaveClass(/active/)
      await expect(page.locator('.map-canvas:visible')).toBeVisible()
    }
  } finally {
    await app.close()
    server.closeAllConnections()
    await new Promise<void>((done) => server.close(() => done()))
    await rm(folder, { recursive: true, force: true })
  }
})
