import { test, expect, _electron as electron } from '@playwright/test'
import { createServer } from 'node:http'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('controlled HTTP model → real observation tool → Vue stream, reconnect and cancel', async () => {
  test.setTimeout(180000)
  let observationId = '',
    toolRequests = 0,
    modelRequests = 0
  let scenario: 'normal' | 'slow' | 'failure' = 'normal'
  const modelInputs: { scenario: string; users: string }[] = []
  const results: unknown[] = []
  // This local model fixture only tests HTTP/protocol/lifecycle, not real LLM behavior.
  const server = createServer(async (request, response) => {
    const buffers: Buffer[] = []
    for await (const chunk of request) buffers.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(buffers).toString('utf8'))
    modelRequests++
    const messages = body.messages as { role: string; content: unknown }[]
    modelInputs.push({
      scenario,
      users: JSON.stringify(
        messages.filter((message) => message.role === 'user').map((message) => message.content),
      ),
    })
    // Harness may append a user-channel framework reminder after the human goal.
    const goal = [...messages]
      .reverse()
      .find(
        (message) =>
          message.role === 'user' &&
          /读取本次观测|取消测试|失败测试/.test(JSON.stringify(message.content)),
      )
    const goalText = JSON.stringify(goal?.content || '')
    const lastUser = goal ? messages.lastIndexOf(goal) : -1
    let lastTool = -1
    messages.forEach((message, index) => {
      if (message.role === 'tool') lastTool = index
    })
    if (goalText.includes('失败测试')) {
      response.writeHead(503, { 'content-type': 'application/json' })
      response.end(
        JSON.stringify({
          error: { message: 'sensitive-test-provider-detail', type: 'test_failure' },
        }),
      )
      return
    }
    response.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' })
    const write = (delta: object, finish: string | null = null) =>
      response.write(
        `data: ${JSON.stringify({ id: `test-${modelRequests}`, object: 'chat.completion.chunk', created: 1, model: 'controlled-http-fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`,
      )
    if (lastTool < lastUser) {
      toolRequests++
      write({
        role: 'assistant',
        tool_calls: [
          {
            index: 0,
            id: `read-${toolRequests}`,
            type: 'function',
            function: {
              name: 'read_observation',
              arguments: JSON.stringify({ observation_id: observationId }),
            },
          },
          {
            index: 1,
            id: `plan-${toolRequests}`,
            type: 'function',
            function: {
              name: 'write_plan',
              arguments: JSON.stringify({
                items: [
                  { id: 'read', content: '读取观测', status: 'completed' },
                  { id: 'verify', content: '核对工具结果', status: 'in_progress' },
                ],
              }),
            },
          },
        ],
      })
      write({}, 'tool_calls')
      response.end('data: [DONE]\n\n')
      return
    }
    for (const message of messages.slice(lastUser + 1).filter((item) => item.role === 'tool')) {
      try {
        const result = JSON.parse(String(message.content))
        if (result.id === observationId) results.push(result)
      } catch {
        /* Plan tools return readable text. */
      }
    }
    const slow = goalText.includes('取消测试')
    const text = slow
      ? Array.from({ length: 100 }, (_, index) => `片段${index} `)
      : [
          '## 检查结果\n\n已读取',
          '**协议观测**',
          '，',
          '工具结果',
          '已核对',
          '\n\n| 数据 | 结果 |\n| --- | --- |\n| 观测 | 已读取 |\n\n```python\nprint("中文")\n```\n\n<img src=x onerror=alert(1)>',
        ]
    write({ role: 'assistant', content: '' })
    let index = 0
    const timer = setInterval(() => {
      if (index < text.length) write({ content: text[index++] })
      else {
        clearInterval(timer)
        write({}, 'stop')
        response.end('data: [DONE]\n\n')
      }
    }, 500)
    response.on('close', () => clearInterval(timer))
  })
  await new Promise<void>((resolveListening) => server.listen(0, '127.0.0.1', resolveListening))
  const address = server.address() as { port: number }
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-agent-e2e-'))
  const workspace = join(directory, '中文 Agent 项目')
  await mkdir(workspace)
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const page = await app.firstWindow()
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await expect(page.locator('.start-page')).toBeVisible()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.conversation')).toBeVisible()
    const credentials = await page.evaluate(() => window.yzpt.backend())
    const rest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(credentials.baseUrl + path, {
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
    const experiment = await rest('/api/v1/experiments', 'POST', { code: 'T01', name: '协议实验' })
    const sensors = await rest('/api/v1/sensors')
    const observation = await rest('/api/v1/observations', 'POST', {
      experiment_id: experiment.id,
      code: 'R01',
      name: '协议观测',
      observed_at: '2026-11-16T00:00:00Z',
      sensor_profile_id: sensors[0].id,
    })
    observationId = observation.id
    await rest('/api/v1/agent/config', 'PUT', {
      provider: 'openai-compatible',
      model_id: 'controlled-http-fixture',
      base_url: `http://127.0.0.1:${address.port}/v1`,
    })
    await page.reload()
    await expect(page.locator('.conversation')).toBeVisible()
    await page.evaluate(async (id) => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().openObservation(id)
    }, observationId)
    let submitted = 0
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url().endsWith('/agent/runs')) submitted++
    })
    const prompt = page.getByRole('textbox', { name: '任务目标', exact: true })
    await prompt.fill('输入法确认')
    await prompt.dispatchEvent('compositionstart')
    await prompt.press('Enter')
    await prompt.dispatchEvent('compositionend')
    await prompt.press('Shift+Enter')
    expect(submitted).toBe(0)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await page.getByRole('button', { name: 'Agent', exact: true }).click()
    await expect(prompt).toBeFocused()
    const created = page.waitForResponse(
      (response) =>
        response.url().endsWith('/agent/runs') && response.request().method() === 'POST',
    )
    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('读取本次观测')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const run = await (await created).json()
    await expect(
      page.locator('.tool-activity[data-tool="read_observation"] > summary'),
    ).toBeVisible()
    await expect(page.locator('.agent-plan')).toContainText('核对工具结果')
    await expect(page.locator('.agent-message.assistant .message-text')).toContainText('已读取')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.ribbon')).toBeVisible()
    await page.getByRole('button', { name: 'Agent', exact: true }).click()
    await page.reload()
    await expect(page.locator('.agent-history .run-entry').first()).toBeVisible()
    await page.locator('.agent-history .run-entry').first().click()
    await expect(page.locator('.agent-message.assistant .message-text')).toContainText(
      '工具结果已核对',
    )
    await expect
      .poll(async () => (await rest(`/api/v1/agent/runs/${run.id}`)).status)
      .toBe('completed')
    await expect(page.locator('.markdown-body h2')).toHaveText('检查结果')
    await expect(page.locator('.markdown-body table')).toBeVisible()
    await expect(page.locator('.markdown-body pre code')).toContainText('print')
    await expect(page.locator('.markdown-body img')).toHaveCount(0)
    expect(submitted).toBe(1)
    expect(toolRequests).toBe(1)
    expect(results).toContainEqual(expect.objectContaining({ id: observationId, name: '协议观测' }))
    for (const [width, height] of [
      [1366, 768],
      [1920, 1080],
    ]) {
      await app.evaluate(
        ({ BrowserWindow }, size) => BrowserWindow.getAllWindows()[0].setSize(size[0], size[1]),
        [width, height],
      )
      for (const theme of ['light', 'dark']) {
        if ((await page.locator('html').getAttribute('data-theme')) !== theme)
          await page.locator('.titlebar-button').click()
        await page.waitForTimeout(200)
        await page.screenshot({ path: `../../artifacts/agent-http-${width}-${theme}.png` })
      }
    }
    const cancellation = page.waitForResponse(
      (response) =>
        response.url().endsWith('/agent/runs') && response.request().method() === 'POST',
    )
    scenario = 'slow'
    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('取消测试')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const cancelRun = await (await cancellation).json()
    await expect
      .poll(() =>
        modelInputs
          .filter((item) => item.scenario === 'slow')
          .map((item) => item.users)
          .join('\n'),
      )
      .toContain('取消测试')
    await expect(page.locator('.agent-message.assistant .message-text').last()).toContainText(
      '片段0',
    )
    const postCountBeforeInput = submitted
    const inputResponse = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/agent/runs/${cancelRun.id}/inputs`) &&
        response.request().method() === 'POST',
    )
    await prompt.fill('补充检查传感器信息')
    await page.getByRole('button', { name: '补充输入', exact: true }).click()
    expect((await (await inputResponse).json()).id).toBe(cancelRun.id)
    await expect(page.locator('.supplemental-input')).toContainText('补充检查传感器信息')
    expect(submitted).toBe(postCountBeforeInput)
    await page.getByRole('button', { name: '取消运行', exact: true }).click()
    await expect
      .poll(async () => (await rest(`/api/v1/agent/runs/${cancelRun.id}`)).status)
      .toBe('cancelled')
    const failure = page.waitForResponse(
      (response) =>
        response.url().endsWith('/agent/runs') && response.request().method() === 'POST',
    )
    scenario = 'failure'
    await prompt.fill('失败测试')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const failedRun = await (await failure).json()
    await expect
      .poll(() =>
        modelInputs
          .filter((item) => item.scenario === 'failure')
          .map((item) => item.users)
          .join('\n'),
      )
      .toContain('失败测试')
    await expect
      .poll(async () => (await rest(`/api/v1/agent/runs/${failedRun.id}`)).status)
      .toBe('failed')
    await expect(page.locator('.conversation')).toContainText('模型请求失败')
    await expect(page.locator('.conversation')).not.toContainText('sensitive-test-provider-detail')
    expect(errors).toEqual([])
  } finally {
    await app.close()
    server.closeAllConnections()
    await new Promise<void>((done) => server.close(() => done()))
  }
})
