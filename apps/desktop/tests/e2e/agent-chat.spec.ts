import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { serveRecommendations } from './recommendationFixture'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('Agentic edits, regenerates, continues and restores a Mermaid conversation', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-chat-'))
  const workspace = join(directory, '中文 对话项目')
  const archivePath = join(directory, '历史.json')
  const documentPath = join(directory, '田间记录.txt')
  await mkdir(workspace)
  await writeFile(documentPath, '田间试验简报', 'utf8')

  let answers = 0
  let releaseDraft = () => {}
  const draftGate = new Promise<void>((done) => { releaseDraft = done })
  const requests: { messages: { role: string; content: string }[]; tools?: unknown[] }[] = []
  const server = createServer(async (request, response) => {
    const chunks: Buffer[] = []
    for await (const chunk of request) chunks.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    if (serveRecommendations(body, response)) return
    const naming = JSON.stringify(body.messages).includes('Name this conversation')
    if (!naming) requests.push(body)
    if (naming && !body.stream) {
      response.writeHead(200, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify({
        id: 'title', object: 'chat.completion', created: 1, model: 'fixture',
        choices: [{ index: 0, message: { role: 'assistant', content: '田间试验流程' }, finish_reason: 'stop' }],
      }))
      return
    }
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    const chunk = (delta: object, finish: string | null = null) =>
      `data: ${JSON.stringify({ id: 'chat', object: 'chat.completion.chunk', created: 1, model: 'fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`
    const lastUser = body.messages.filter((message: { role: string }) => message.role === 'user').at(-1)
    if (JSON.stringify(lastUser?.content || '').includes('预览结构化结果')
        && !body.messages.some((message: { tool_call_id?: string }) => message.tool_call_id === 'staged-table')) {
      response.write(chunk({ role: 'assistant', tool_calls: [{
        index: 0, id: 'staged-table', type: 'function', function: {
          name: 'show_result_table',
          arguments: '{"title":"实时预览","columns":["阶段"],"rows":[{"cells":["第一行"]}',
        },
      }] }))
      await Promise.race([draftGate, new Promise((done) => setTimeout(done, 8000))])
      response.end(chunk({ tool_calls: [{ index: 0, function: {
        arguments: ',{"cells":["第二行"]}]}',
      } }] }) + chunk({}, 'tool_calls') + 'data: [DONE]\n\n')
      return
    }
    if (!naming && !answers && !body.messages.some((message: { role: string }) => message.role === 'tool')) {
      response.end(chunk({ role: 'assistant', tool_calls: [{
        index: 0, id: 'present-table', type: 'function', function: {
          name: 'show_result_table', arguments: JSON.stringify({
            title: '调查方式', columns: ['方式', '用途'],
            rows: [{ cells: ['样方调查', '记录小区数据'], source_url: 'https://example.com/trial' }],
          }),
        },
      }] }) + chunk({}, 'tool_calls') + 'data: [DONE]\n\n')
      return
    }
    const content = naming ? '田间试验流程' : [
      `## 回答 ${++answers}`,
      '',
      '田间调查用于记录小区数据。[来源](https://example.com/trial)',
      '',
      '```mermaid',
      'flowchart TD',
      '  A["田间数据"] --> G{"质检通过？"}',
      '  F["返回复核"]',
      '  G -->|否| F  G -->|是| H["生成结果"]',
      '```',
    ].join('\n')
    response.end(chunk({ role: 'assistant', content }) + chunk({}, 'stop') + 'data: [DONE]\n\n')
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const { port } = server.address() as { port: number }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.launcher-tile.primary')).toBeVisible()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await page.getByRole('option', { name: /320682.*如皋市/ }).click()
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agentic-workspace:not(.home) .conversation')).toBeVisible()
    const connection = await page.evaluate(() => window.yzpt.backend())
    const configured = await fetch(connection.baseUrl + '/api/v1/agent/profiles', {
      method: 'PUT',
      headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        active_profile_id: 'fixture',
        profiles: [{ id: 'fixture', name: 'Fixture', provider: 'openai-compatible',
          base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
      }),
    })
    expect(configured.ok).toBe(true)
    let reveal!: () => void
    const pendingRecommendations = new Promise<void>((resolve) => { reveal = resolve })
    await page.route('**/api/v1/agent/recommendations', async route => {
      await pendingRecommendations
      await route.continue()
    }, { times: 1 })
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    const requested = page.waitForRequest('**/api/v1/agent/recommendations')
    await page.reload()
    const composer = page.getByRole('textbox', { name: '任务目标' })
    await expect(composer).toBeEnabled()
    await requested
    try {
      await expect(page.locator('.recommendation-slot > *')).toHaveCount(0)
      await composer.fill('现有草稿')
    } finally {
      reveal()
    }
    await expect(page.getByRole('button', { name: '查看当前工作区', exact: true })).toBeVisible()
    const delays = await page.locator('.recommendation-entry').evaluateAll(entries =>
      entries.map(entry => parseFloat(getComputedStyle(entry).animationDelay)),
    )
    expect(delays).toHaveLength(3)
    expect(delays[1]).toBeGreaterThan(delays[0])
    expect(delays[2]).toBeGreaterThan(delays[1])
    await page.locator('.conversation').screenshot({
      path: test.info().outputPath('recommendations-home.png'), animations: 'disabled',
    })
    const created = await fetch(connection.baseUrl + '/api/v1/experiments', {
      method: 'POST', headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '推荐刷新试验' }),
    })
    expect(created.ok).toBe(true)
    await expect(page.getByRole('button', { name: '查看推荐刷新试验', exact: true })).toBeVisible()
    await expect(composer).toHaveValue('现有草稿')
    await composer.focus()
    await composer.press('Home')
    await page.getByRole('button', { name: '编辑推荐', exact: true }).first().click()
    await expect(composer).toHaveValue('查看推荐刷新试验现有草稿')
    await composer.fill('')

    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, documentPath)
    await page.getByRole('button', { name: '添加附件', exact: true }).click()
    await expect(page.locator('.composer-tokens')).toContainText('田间记录.txt')
    const deepSearch = page.getByRole('button', { name: '深度搜索', exact: true })
    await expect(deepSearch).toHaveAttribute('aria-pressed', 'false')
    await deepSearch.click()
    await expect(deepSearch).toHaveAttribute('aria-pressed', 'true')
    await page.route('**/api/v1/agent/web/icon?**', (route) => route.fulfill({
      contentType: 'image/png',
      body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uoAAAAASUVORK5CYII=', 'base64'),
    }))
    await page.route('**/api/v1/agent/runs/*/agui?**', async (route) => {
      const response = await route.fetch()
      const body = await response.text()
      const end = Math.max(0, ...[...body.matchAll(/^id: (\d+)$/gm)].map((match) => Number(match[1])))
      const events = [
        { type: 'TOOL_CALL_START', toolCallId: 'site-fixture', toolCallName: 'search_web' },
        { type: 'TOOL_CALL_END', toolCallId: 'site-fixture' },
        { type: 'TOOL_CALL_RESULT', messageId: 'site-result', toolCallId: 'site-fixture', role: 'tool',
          content: JSON.stringify({ results: [{ url: 'https://example.com/trial', title: '田间试验资料', snippet: '田间试验网页摘要' }] }) },
      ]
      const tail = events.map((event, index) => `id: ${end + index + 1}\ndata: ${JSON.stringify(event)}\n\n`).join('')
      await route.fulfill({ response, body: body + tail })
    }, { times: 1 })
    await composer.fill('原始问题')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    await expect(page.getByRole('heading', { name: '回答 1' })).toBeVisible()
    const graph = page.getByRole('img', { name: 'Mermaid 图表' })
    await expect.poll(() => graph.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(0)
    const diagram = await graph.evaluate(async (image: HTMLImageElement) => {
      const svg = new DOMParser().parseFromString(await (await fetch(image.src)).text(), 'image/svg+xml')
      return { labels: svg.documentElement.textContent, edges: svg.querySelectorAll('.flowchart-link').length }
    })
    expect(diagram.labels).toContain('返回复核')
    expect(diagram.labels).toContain('生成结果')
    expect(diagram.edges).toBe(3)
    await expect(page.locator('pre[data-language="mermaid"] code')).toContainText('G -->|否| F  G -->|是|')
    const followUpSlot = page.locator('.recommendation-slot:not(.recommendation-home)')
    await followUpSlot.scrollIntoViewIfNeeded()
    const followUp = followUpSlot.locator('.recommendation-entry')
    await expect(followUp.first()).toBeVisible()
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().setAppearance({ motion: 'system' })
    })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect(followUp.first()).toHaveCSS('animation-name', 'none')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    expect(JSON.stringify(requests[0].tools)).toContain('search_web')
    await expect(page.locator('.ou-table')).toContainText('样方调查')
    await expect(page.locator('.ou-table').getByRole('link', { name: '查看来源' })).toHaveAttribute('href', 'https://example.com/trial')
    await expect(page.getByRole('button', { name: '朗读回答', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '1 个网页' })).toBeVisible()
    await expect.poll(() =>
      page.getByRole('button', { name: '1 个网页' }).evaluate((button) =>
        button.getBoundingClientRect().width / (button.parentElement?.getBoundingClientRect().width || 1),
      ),
    ).toBeLessThan(0.55)
    await expect(page.locator('.web-source-trigger .web-site-icon img')).toBeVisible()
    await page.getByLabel('网页来源 1', { exact: true }).click()
    await expect(page.locator('.web-source-panel a.selected')).toContainText('田间试验资料')
    await expect(page.locator('.web-source-panel a.selected')).toContainText('田间试验网页摘要')
    await page.locator('.web-source-panel').getByRole('button', { name: '关闭', exact: true }).click()

    const turn = page.locator('.messages .turn')
    await turn.hover()
    await turn.getByRole('button', { name: '编辑', exact: true }).click()
    await turn.getByRole('textbox', { name: '编辑' }).fill('修改后的问题')
    await turn.getByRole('button', { name: '重新发送', exact: true }).click()
    await expect(page.getByRole('heading', { name: '回答 2' })).toBeVisible()
    await expect(page.getByText('原始问题', { exact: true })).toHaveCount(0)
    await expect(turn).toHaveCount(1)
    expect(JSON.stringify(requests.at(-1)?.messages)).not.toContain('原始问题')

    await turn.getByRole('button', { name: '重新生成' }).click()
    await expect(page.getByRole('heading', { name: '回答 3' })).toBeVisible()
    await turn.getByRole('button', { name: '继续生成' }).click()
    await expect(page.getByRole('heading', { name: '回答 4' })).toBeVisible()
    await expect(page.locator('.messages .user-bubble')).toHaveCount(1)

    await page.evaluate(async (port) => {
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      await useAgent().saveProfiles({
        active_profile_id: 'fixture',
        profiles: [
          { id: 'fixture', name: 'Fixture', provider: 'openai-compatible',
            base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] },
          { id: 'deepseek', name: 'DeepSeek', base_url: 'https://api.deepseek.com', enabled: true,
            selected_model_id: 'deepseek-chat', models: [{ model_id: 'deepseek-chat' }] },
        ],
        api_keys: { deepseek: 'fixture-tts-key' },
      })
    }, port)
    await page.route('**/api/v1/agent/tts', (route) => route.fulfill({
      contentType: 'application/octet-stream', body: Buffer.alloc(24000 * 2 * 4),
    }))
    const ttsRequest = page.waitForRequest((request) => request.url().endsWith('/api/v1/agent/tts'))
    await turn.last().getByRole('button', { name: '朗读回答' }).click()
    expect((await ttsRequest).postDataJSON().text).toContain('田间调查')
    await turn.last().getByRole('button', { name: '停止朗读' }).click()

    await app.evaluate(({ dialog }, path) => {
      dialog.showSaveDialog = async () => ({ canceled: false, filePath: path })
    }, archivePath)
    await page.getByRole('button', { name: '对话历史', exact: true }).click()
    await page.getByText('导出历史对话', { exact: true }).click()
    await expect.poll(async () => {
      const contents = await readFile(archivePath, 'utf8').catch(() => '{}')
      return JSON.parse(contents).format
    }).toBe('yzpt-chat-history')
    await page.locator('input[type=file][accept*=".json"]').setInputFiles(archivePath)
    await expect(page.getByText('已导入 1 个会话。')).toBeVisible()
    await expect(page.locator('.archived-attachments')).toContainText('田间记录.txt')
    await expect(page.getByRole('heading', { name: '回答 4' })).toBeVisible()

    const homeRequest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(connection.baseUrl + '/api/v1/agent' + path, {
        method,
        headers: {
          Authorization: `Bearer ${connection.token}`,
          'X-Agent-Scope': 'home',
          'Content-Type': 'application/json',
        },
        body: body ? JSON.stringify(body) : undefined,
      })
      expect(response.ok).toBe(true)
      return response.json()
    }
    const homeRun = await homeRequest('/runs', 'POST', {
      request_id: 'global-chat', prompt: '全局试验记录',
    })
    await expect.poll(async () => (await homeRequest('/runs/' + homeRun.id)).status).toBe('completed')
    await homeRequest('/sessions/' + homeRun.conversation_id, 'PATCH', { title: '全局试验会话' })
    await page.reload()
    await page.locator('.conversation-entry .entry-open').filter({ hasText: '全局试验会话' }).click()
    await page.getByRole('button', { name: '添加附件', exact: true }).click()
    await page.locator('.composer-tokens .attachment-open:enabled')
      .filter({ hasText: '田间记录.txt' }).click()
    await expect(page.locator('.preview-text')).toContainText('田间试验简报')
    await composer.fill('继续处理附件内容')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    await expect(page.getByRole('heading', { name: '回答 6' })).toBeVisible()
    await expect(turn.last().getByRole('button', { name: '重新生成' })).toBeEnabled()

    await page.keyboard.press('ControlOrMeta+,')
    await page.getByRole('tab', { name: '通用', exact: true }).click()
    const settings = page.getByRole('dialog')
    await settings.getByRole('switch', { name: '联网搜索', exact: true }).click()
    await expect(settings.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'false')
    await settings.getByRole('combobox', { name: 'DeepSeek 朗读音色' }).click()
    await page.getByRole('option', { name: '暗潮 · 男声' }).click()
    await expect(settings.getByRole('combobox', { name: 'DeepSeek 朗读音色' })).toContainText('暗潮')
    await settings.getByRole('button', { name: '关闭', exact: true }).click()
    await expect(page.getByRole('button', { name: '深度搜索', exact: true })).toHaveCount(0)

    await composer.fill('使用 OpenUI 预览结构化结果')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const draft = page.locator('.openui-surface.surface-draft')
    await expect(draft).toContainText('第一行')
    await expect(draft).toHaveAttribute('aria-busy', 'true')
    await expect(page.locator('[data-surface="result-table"]').filter({ hasText: '实时预览' })).toHaveCount(0)
    releaseDraft()
    const final = page.locator('[data-surface="result-table"]').filter({ hasText: '实时预览' })
    await expect(final).toContainText('第二行')
    await expect(draft).toHaveCount(0)
  } finally {
    releaseDraft()
    await app.close()
    await new Promise<void>((done) => server.close(() => done()))
    await rm(directory, { recursive: true, force: true })
  }
})
