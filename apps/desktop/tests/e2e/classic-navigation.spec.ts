import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { createServer } from 'node:http'
import { execFileSync } from 'node:child_process'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('metadata writes sync into Classic; Agent buttons navigate without another run', async () => {
  test.setTimeout(180000)
  let experimentId = '',
    observationId = '',
    resultSetId = ''
  // Controlled model tests the real HTTP/Harness/UI path, not model reasoning quality.
  const server = createServer(async (request, response) => {
    const chunks: Buffer[] = []
    for await (const chunk of request) chunks.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(chunks).toString())
    const tools = body.messages.filter((m: { role: string }) => m.role === 'tool')
    const message =
      tools.length >= 2
        ? { role: 'assistant', content: `已提供入口，成果内部编号 ${resultSetId}。` }
        : {
            role: 'assistant',
            content: null,
            tool_calls: [
              {
                id: `classic-${tools.length}`,
                type: 'function',
                function: {
                  name: tools.length ? 'show_classic_results' : 'show_classic_pages',
                  arguments: JSON.stringify(tools.length ? {
                    targets: [{ type: 'phenotype_result_set', id: resultSetId, label: '查看小麦覆盖度成果' }],
                  } : {
                    links: [
                      { page: 'overview', experiment_id: experimentId, label: '查看玉米试验' },
                      { page: 'map', observation_id: observationId, label: '查看玉米观测' },
                    ],
                  }),
                },
              },
            ],
          }
    // Title generation is independent and uses a non-stream response.
    if (!body.stream) {
      response.writeHead(200, { 'content-type': 'application/json' })
      response.end(
        JSON.stringify({
          id: 'title',
          object: 'chat.completion',
          created: 1,
          model: 'fixture',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: '玉米试验入口' },
              finish_reason: 'stop',
            },
          ],
        }),
      )
      return
    }
    response.writeHead(200, { 'content-type': 'text/event-stream' })
    const chunk = (delta: object, finish: string | null) =>
      `data: ${JSON.stringify({
        id: 'fixture',
        object: 'chat.completion.chunk',
        created: 1,
        model: 'fixture',
        choices: [{ index: 0, delta, finish_reason: finish }],
      })}\n\n`
    const delta =
      'tool_calls' in message
        ? {
            role: 'assistant',
            tool_calls: message.tool_calls!.map((call, index) => ({ ...call, index })),
          }
        : message
    response.end(
      chunk(delta, null) +
        chunk({}, 'tool_calls' in message ? 'tool_calls' : 'stop') +
        'data: [DONE]\n\n',
    )
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-classic-links-'))
  const fixture = JSON.parse(
    execFileSync(
      resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
      [resolve('../../backend/tests/create_presentation_fixture.py'), directory, '--classic-result'],
      {
        env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: resolve('../../backend') },
        encoding: 'utf8',
      },
    ),
  ) as { settings: string; experiment: string; result_set: string }
  resultSetId = fixture.result_set
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: fixture.settings,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await expect(page.locator('.startup')).toHaveCount(0)
    await expect(page.locator('.agentic-workspace')).toBeVisible()
    const credentials = await page.evaluate(() => window.yzpt.backend())
    const rest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(credentials.baseUrl + '/api/v1' + path, {
        method,
        headers: {
          Authorization: `Bearer ${credentials.token}`,
          'Content-Type': 'application/json',
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      })
      expect(response.ok).toBe(true)
      return response.json()
    }
    const before = await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      return { experiment: useWorkbench().experimentId, observation: useWorkbench().observationId }
    })
    const experiment = await rest('/experiments', 'POST', {
      name: '2025邓州玉米试验',
      crop: '玉米',
    })
    experimentId = experiment.id
    const sensors = await rest('/sensors')
    const observation = await rest('/observations', 'POST', {
      experiment_id: experimentId,
      name: '玉米六月观测',
      observed_at: '2025-06-10',
      sensor_profile_id: sensors[0].id,
    })
    observationId = observation.id
    // No manual refresh or mode switch: durable metadata events must update the shared store.
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().experiments.map((item: { name: string }) => item.name)
        }),
      )
      .toContain('2025邓州玉米试验')
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        return {
          experiment: useWorkbench().experimentId,
          observation: useWorkbench().observationId,
        }
      }),
    ).toEqual(before)
    await rest('/agent/profiles', 'PUT', {
      active_profile_id: 'fixture',
      profiles: [{ id: 'fixture', name: 'Fixture', base_url: `http://127.0.0.1:${(server.address() as { port: number }).port}/v1`,
        selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
    })
    await page.reload()
    await page.locator('.composer textarea').fill('提供试验、观测及小麦覆盖度成果的 Classic 入口')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    await expect(page.getByRole('button', { name: '查看玉米观测', exact: true })).toBeVisible()
    await expect.poll(async () => (await rest('/agent/runs'))[0].status).toBe('completed')
    await expect(page.getByText(/已提供入口，成果内部编号/)).not.toContainText(resultSetId)
    await page
      .locator('.conversation')
      .screenshot({ path: test.info().outputPath('classic-buttons.png') })
    await page.getByRole('button', { name: '查看玉米试验', exact: true }).click()
    await expect(page.locator('.shared-evidence .explorer')).toBeVisible()
    await expect(page.locator('.explorer')).toContainText('2025邓州玉米试验')
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        return useWorkbench().experimentId
      }),
    ).toBe(experimentId)
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await page.getByRole('button', { name: '查看玉米观测', exact: true }).click()
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().observationId
        }),
      )
      .toBe(observationId)
    await expect(page.locator('.map-canvas').last()).toBeVisible()
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await page.getByRole('button', { name: '查看小麦覆盖度成果', exact: true }).click()
    const focused = page.locator('.focused-result-set')
    await expect(focused).toBeVisible()
    await expect(focused).toContainText('测量记录 2')
    await focused.getByRole('button', { name: '小麦覆盖度与 ExG' }).click()
    await expect(page.locator('.task-center')).toBeVisible()
    await expect(page.locator('.task-center tbody tr')).toHaveCount(1)
    await expect(page.locator('.task-center tbody')).toContainText('小麦覆盖度与 ExG')
    expect((await rest('/agent/runs')).length).toBe(1)
    expect(errors).toEqual([])
  } catch (error) {
    await page.screenshot({ path: test.info().outputPath('classic-navigation-failure.png') })
    throw error
  } finally {
    await app.close()
    server.close()
  }
})
