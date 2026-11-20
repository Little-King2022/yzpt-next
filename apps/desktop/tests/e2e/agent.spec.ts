import { test, expect, _electron as electron } from '@playwright/test'
import { serveRecommendations } from './recommendationFixture'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, readFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { applyE2eStyle, artifact } from './style'

test('controlled HTTP model → real observation tool → Vue stream, reconnect and cancel', async () => {
  test.setTimeout(180000)
  let observationId = '',
    toolRequests = 0,
    titleRequests = 0,
    modelRequests = 0
  let scenario: 'normal' | 'slow' | 'failure' | 'ui' = 'normal'
  const modelInputs: { scenario: string; users: string }[] = []
  const results: unknown[] = []
  // This local model fixture only tests HTTP/protocol/lifecycle, not real LLM behavior.
  const server = createServer(async (request, response) => {
    const buffers: Buffer[] = []
    for await (const chunk of request) buffers.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(buffers).toString('utf8'))
    if (serveRecommendations(body, response)) return
    const messages = body.messages as { role: string; content: unknown; tool_call_id?: string }[]
    // Conversation naming is a separate asynchronous request; answer it with a plain title.
    if (JSON.stringify(messages).includes('Name this conversation')) {
      titleRequests++
      if (!body.stream) {
        response.writeHead(200, { 'content-type': 'application/json' })
        response.end(
          JSON.stringify({
            id: 'title',
            object: 'chat.completion',
            created: 1,
            model: 'controlled-http-fixture',
            choices: [
              {
                index: 0,
                message: { role: 'assistant', content: '协议观测核查' },
                finish_reason: 'stop',
              },
            ],
            usage: { prompt_tokens: 10, completion_tokens: 4, total_tokens: 14 },
          }),
        )
        return
      }
      response.writeHead(200, { 'content-type': 'text/event-stream' })
      const chunk = (delta: object, finish: string | null = null) =>
        `data: ${JSON.stringify({ id: 'title', object: 'chat.completion.chunk', created: 1, model: 'controlled-http-fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`
      response.end(
        chunk({ role: 'assistant', content: '协议观测核查' }) +
          chunk({}, 'stop') +
          'data: [DONE]\n\n',
      )
      return
    }
    modelRequests++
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
          /读取本次观测|取消测试|失败测试|界面测试|代码草稿测试|A2UI action/.test(
            JSON.stringify(message.content),
          ),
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
    if (
      goalText.includes('A2UI action') ||
      (goalText.includes('界面测试') && lastTool > lastUser)
    ) {
      write({
        role: 'assistant',
        content: goalText.includes('A2UI action') ? '已收到选择 R01' : '请选择观测',
      })
      write({}, 'stop')
      response.end('data: [DONE]\n\n')
      return
    }
    if (goalText.includes('界面测试')) {
      const surface = {
        version: '1.0',
        createSurface: {
          surfaceId: 'pick',
          catalogId: 'yzpt://a2ui/catalog/v1',
          title: '选择观测',
          components: [
            { id: 'root', component: 'Column', children: ['count', 'chart', 'choice', 'go'] },
            {
              id: 'chart',
              component: 'BarChart',
              data: { '@path': '/bars' },
              unit: 'cm',
            },
            {
              id: 'count',
              component: 'Metric',
              label: '小区',
              value: { '@path': '/count' },
              unit: '个',
            },
            {
              id: 'choice',
              component: 'ChoicePicker',
              label: '观测',
              options: [{ label: 'R01', value: 'r01' }],
              value: { '@path': '/selected' },
              variant: 'mutuallyExclusive',
            },
            { id: 'go_label', component: 'Text', text: '确认' },
            {
              id: 'go',
              component: 'Button',
              child: 'go_label',
              variant: 'primary',
              action: {
                event: { name: 'confirm', context: { selected: { '@path': '/selected' } } },
              },
            },
          ],
          dataModel: {
            count: 6,
            selected: [],
            bars: [
              { label: 'R01', value: 92.4 },
              { label: 'R02', value: 46.2 },
            ],
          },
        },
      }
      write({
        role: 'assistant',
        tool_calls: [
          {
            index: 0,
            id: 'ui-1',
            type: 'function',
            function: { name: 'render_ui', arguments: JSON.stringify({ messages: [surface] }) },
          },
        ],
      })
      write({}, 'tool_calls')
      response.end('data: [DONE]\n\n')
      return
    }
    if (goalText.includes('代码草稿测试')) {
      const wrote = messages.slice(lastUser + 1).some((message) => message.tool_call_id === 'code-draft-1')
      if (!wrote) {
        const load = lastTool < lastUser
        write({
          role: 'assistant',
          tool_calls: [{
            index: 0,
            id: load ? 'load-code-draft-1' : 'code-draft-1',
            type: 'function',
            function: load ? { name: 'load_capability', arguments: '{"id":"code_workspace"}' } : {
              name: 'code_write_file',
              arguments: JSON.stringify({ path: '结果摘要.py', content: 'print("草稿")\n' }),
            },
          }],
        })
        write({}, 'tool_calls')
      } else {
        write({ role: 'assistant', content: '代码草稿已写入' })
        write({}, 'stop')
      }
      response.end('data: [DONE]\n\n')
      return
    }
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
    if (scenario === 'normal') {
      write({ reasoning_content: '先核对观测数据，' })
      write({ reasoning_content: '再整理结果。' })
    }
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
  const speechModel = process.env.YZPT_ASR_MODEL_DIR ||
    join(process.env.APPDATA || '', 'YZPT', 'models', 'asr', 'sense-voice-small')
  const speechReady = existsSync(join(speechModel, 'model.int8.onnx'))
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
      ...(speechReady ? { YZPT_ASR_MODEL_DIR: speechModel } : {}),
    },
  })
  const page = await app.firstWindow()
  await applyE2eStyle(page)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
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
      expect(response.ok, `${method} ${path}: ${response.status} ${await response.clone().text()}`).toBe(true)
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
    const field = await rest('/api/v1/fields', 'POST', {
      observation_id: observationId,
      code: 'F01',
      name: '验收田块',
      crs: 'EPSG:32650',
    })
    const template = await rest('/api/v1/plot-templates', 'POST', {
      name: '验收小区',
      rows: 2,
      columns: 3,
      width: 2,
      height: 5,
      gap_x: 1,
      gap_y: 1,
      angle: 0,
      origin_x: 500000,
      origin_y: 3300000,
      crs: 'EPSG:32650',
    })
    const savedPlots = await rest('/api/v1/plots:batch', 'POST', {
      ...template,
      observation_id: observationId,
      field_id: field.id,
    })
    await rest('/api/v1/agent/profiles', 'PUT', {
      active_profile_id: 'fixture',
      profiles: [{ id: 'fixture', name: 'Fixture', base_url: `http://127.0.0.1:${address.port}/v1`,
        selected_model_id: 'controlled-http-fixture',
        models: [{ model_id: 'controlled-http-fixture', show_reasoning: true }] }],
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
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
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
    // Task-scoped execution view in the context panel.
    const taskRow = page.locator('.ag-task[data-task="read-1"]')
    await expect(taskRow).toBeVisible()
    await taskRow.click()
    await expect(page.locator('.task-detail[data-task="read-1"]')).toContainText('读取观测')
    await expect(page.locator('.task-detail')).toContainText('observation_id')
    await page.locator('.task-detail').getByRole('button', { name: '关闭', exact: true }).click()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.ribbon')).toBeVisible()
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    // Automatic naming replaces the prompt-derived title without blocking the run.
    await expect
      .poll(async () => (await rest('/api/v1/agent/sessions'))[0]?.title)
      .toBe('协议观测核查')
    await page.reload()
    const entry = page.locator('.conversation-list .conversation-entry').first()
    await expect(entry).toContainText('协议观测核查')
    await entry.locator('.entry-open').click()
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
    const reasoning = page.locator('details.reasoning')
    const reasoningGroup = page.locator('.spine').filter({ has: reasoning }).locator('.spine-head')
    if ((await reasoningGroup.getAttribute('aria-expanded')) === 'false') await reasoningGroup.click()
    await reasoning.locator('summary').click()
    await expect(reasoning.locator('p')).toHaveText('先核对观测数据，再整理结果。')
    await expect(page.locator('.agent-message.assistant .message-text')).not.toContainText('先核对观测数据')
    expect(submitted).toBe(1)
    expect(toolRequests).toBe(1)
    expect(results).toContainEqual(expect.objectContaining({ id: observationId, name: '协议观测' }))
    await page.screenshot({ path: artifact('agentic-http-light') })
    // Real shared domain writes; the HTTP model above remains an explicit test fixture.
    const context = await rest(`/api/v1/agent/plot-context/${observationId}`)
    const proposal = await rest('/api/v1/agent/proposals', 'POST', {
      request_id: 'preview-name',
      run_id: run.id,
      observation_id: observationId,
      title: '小区名称调整',
      base_revision: context.collection.revision,
      base_draft_revision: context.draft_revision,
      apply_if_current: false,
      changes: [{ plot_id: savedPlots.features[0].id, properties: { name: '复核小区' } }],
    })
    const card = page.locator(`[data-proposal="${proposal.id}"]`)
    await expect(card).toContainText('待应用')
    await card.getByRole('button', { name: '查看差异' }).click()
    await expect(page.getByRole('dialog').locator('.proposal-diff')).toContainText('复核小区')
    await expect(page.getByRole('dialog')).toBeVisible()
    await page.waitForTimeout(350)
    await page.screenshot({ path: artifact('agent-proposal-preview') })
    await page.getByRole('dialog').getByRole('button', { name: '应用修改' }).click()
    await expect(card).toContainText('已应用')
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().collection.features[0]?.properties.name
        }),
      )
      .toBe('复核小区')
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const store = useWorkbench()
      const edited = JSON.parse(JSON.stringify(store.collection))
      edited.features[0].properties.name = '人工草稿'
      store.edited(edited)
      await store.flushDraft()
    })
    const draftContext = await rest(`/api/v1/agent/plot-context/${observationId}`)
    const conflict = await rest('/api/v1/agent/proposals', 'POST', {
      request_id: 'conflicting-name',
      run_id: run.id,
      observation_id: observationId,
      title: '复核名称冲突',
      base_revision: draftContext.collection.revision,
      base_draft_revision: draftContext.draft_revision,
      changes: [{ plot_id: savedPlots.features[0].id, properties: { name: '最终复核' } }],
    })
    expect(conflict.state).toBe('conflict')
    const conflictCard = page.locator(`[data-proposal="${conflict.id}"]`)
    await expect(conflictCard).toContainText('有未保存的编辑')
    await page.screenshot({ path: artifact('agent-proposal-conflict') })
    await conflictCard.getByRole('button', { name: '人工接管' }).click()
    await expect(page.locator('.ribbon')).toBeVisible()
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        const store = useWorkbench()
        return {
          dirty: store.dirty,
          name: store.collection.features[0].properties.name,
          undo: store.canUndo,
        }
      }),
    ).toEqual({ dirty: true, name: '人工草稿', undo: true })
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().savePlots()
    })
    await page.getByRole('button', { name: '交回 Agentic', exact: true }).click()
    await expect(page.locator('.conversation')).toBeVisible()
    await conflictCard.getByRole('button', { name: '查看差异' }).click()
    const rebaseResponse = page.waitForResponse((response) =>
      response.url().endsWith(`/agent/proposals/${conflict.id}:rebase`),
    )
    await page.getByRole('dialog').getByRole('button', { name: '基于新版本预览' }).click()
    expect((await rebaseResponse).ok()).toBe(true)
    const snapshot = await rest('/api/v1/agent/snapshot')
    const rebased = snapshot.proposals.find(
      (item: { source_proposal_id?: string }) => item.source_proposal_id === conflict.id,
    )
    expect(rebased.state).toBe('pending')
    expect(rebased.diff[0].before.properties.name).toBe('人工草稿')
    const rebasedCard = page.locator(`[data-proposal="${rebased.id}"]`)
    await rebasedCard.getByRole('button', { name: '查看差异' }).click()
    await expect(page.getByRole('dialog').locator('.proposal-diff')).toContainText('人工草稿')
    await page.getByRole('dialog').getByRole('button', { name: '应用修改' }).click()
    await expect(rebasedCard).toContainText('已应用')
    await page.reload()
    await page.locator('.conversation-list .conversation-entry .entry-open').first().click()
    await expect(rebasedCard).toContainText('已应用')
    expect((await rest('/api/v1/agent/snapshot')).handoffs[0].active).toBe(false)
    expect((await rest(`/api/v1/plots?observation_id=${observationId}`)).revision).toBe(
      savedPlots.revision + 3,
    )
    // Map, overview and jobs open inside the Agentic panel; the mode never changes.
    await page.locator('.primary-nav').getByRole('button', { name: '概览', exact: true }).click()
    await expect(page.locator('.map-slot .overview')).toBeVisible()
    await page.locator('.primary-nav').getByRole('button', { name: '地图', exact: true }).click()
    await expect(page.locator('.map-slot .map-canvas')).toBeVisible()
    await expect(page.locator('.ribbon')).toBeHidden()
    await expect(page.getByRole('button', { name: 'Agentic', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await page.screenshot({ path: artifact('agentic-panel-map') })
    // Feed the recorded Chinese sample through a real Web Audio stream on all platforms.
    if (speechReady) {
      const clip = await readFile(resolve('../../backend/tests/asr-zh.wav'))
      await page.evaluate((encoded) => {
        navigator.mediaDevices.getUserMedia = async () => {
          const audio = new AudioContext()
          const bytes = Uint8Array.from(atob(encoded), (character) => character.charCodeAt(0))
          const buffer = await audio.decodeAudioData(bytes.buffer)
          const source = audio.createBufferSource()
          const output = audio.createMediaStreamDestination()
          source.buffer = buffer
          source.connect(output)
          await audio.resume()
          source.start(audio.currentTime + 0.15)
          source.onended = () => setTimeout(() => void audio.close(), 1000)
          return output.stream
        }
      }, clip.toString('base64'))
      await prompt.fill('')
      const mic = page.getByRole('button', { name: '语音输入', exact: true })
      await expect(mic).toBeEnabled()
      await mic.click()
      await expect(prompt).toHaveValue(/早上/, { timeout: 20000 })
      await page.getByRole('button', { name: '停止录音', exact: true }).click()
      await expect(page.getByRole('button', { name: '语音输入', exact: true })).toBeVisible()
      await page.screenshot({ path: artifact('agentic-dictation') })
      await prompt.fill('')
    }
    // Folder organisation persists across reloads.
    await page.getByRole('button', { name: '新建文件夹', exact: true }).click()
    const folderName = page.getByRole('textbox', { name: '文件夹名称', exact: true })
    await folderName.fill('协议文件夹')
    await folderName.press('Enter')
    const conversationEntry = page.locator('.conversation-list .conversation-entry').first()
    await conversationEntry.hover()
    await conversationEntry.getByRole('button', { name: '更多', exact: true }).click()
    await page.getByRole('menuitem', { name: '移到文件夹：协议文件夹', exact: true }).click()
    await expect(page.locator('.folder').filter({ hasText: '协议文件夹' })).toContainText(
      '协议观测核查',
    )
    await page.reload()
    await expect(page.locator('.folder').filter({ hasText: '协议文件夹' })).toContainText(
      '协议观测核查',
    )
    // Session list keyboard and context menu: F2 renames, Esc cancels, Delete asks first.
    const sessionRow = page.locator('.conversation-list .entry-open', { hasText: '协议观测核查' })
    await sessionRow.focus()
    await page.keyboard.press('F2')
    const rename = page.getByRole('textbox', { name: '任务名称', exact: true })
    await expect(rename).toBeFocused()
    await rename.fill('不应保存')
    await page.keyboard.press('Escape')
    await expect(rename).toHaveCount(0)
    await expect(sessionRow).toBeFocused()
    await expect(sessionRow).toContainText('协议观测核查')
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+Backspace' : 'Delete')
    const confirmRemove = page.getByRole('alertdialog')
    await expect(confirmRemove).toContainText('协议观测核查')
    await expect(confirmRemove.getByRole('button', { name: '删除', exact: true })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(confirmRemove).toHaveCount(0)
    await expect(sessionRow).toBeVisible()
    await sessionRow.click({ button: 'right' })
    const sessionMenu = page.getByRole('menu', { name: '协议观测核查' })
    await expect(sessionMenu.getByRole('menuitem', { name: /打开/ })).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(sessionMenu.getByRole('menuitem', { name: /重命名/ })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(sessionMenu).toHaveCount(0)
    await page.locator('.folder-toggle', { hasText: '协议文件夹' }).click({ button: 'right' })
    await expect(page.getByRole('menu', { name: '协议文件夹' })).toBeVisible()
    await page.keyboard.press('Escape')
    await page.locator('.conversation-list .conversation-entry .entry-open').first().click()
    // @ references resolve to structured, removable tokens with stable IDs.
    await prompt.fill('@协议')
    await prompt.press('End')
    await expect(page.locator('.mention-picker')).toContainText('协议观测')
    await page
      .locator('.mention-picker [role="option"]')
      .filter({ hasText: '协议观测' })
      .first()
      .click()
    await expect(page.locator('.token.reference')).toContainText('协议观测')
    await page
      .locator('.token.reference')
      .getByRole('button', { name: '删除', exact: true })
      .click()
    await expect(page.locator('.token.reference')).toHaveCount(0)
    // Memory management in settings is backed by the real store.
    await page.keyboard.press('ControlOrMeta+,')
    await page.getByRole('tab', { name: '记忆', exact: true }).click()
    await page.getByRole('button', { name: '添加记忆', exact: true }).click()
    const memoryDialog = page.getByRole('dialog', { name: '添加记忆', exact: true })
    await memoryDialog.getByRole('textbox').first().fill('小区计数先报告当前观测')
    await memoryDialog.getByRole('button', { name: '保存', exact: true }).click()
    await expect(page.locator('.memory-list')).toContainText('小区计数先报告当前观测')
    expect(
      (await rest('/api/v1/agent/memories')).map((item: { content: string }) => item.content),
    ).toContain('小区计数先报告当前观测')
    await page.screenshot({ path: artifact('agentic-settings-memory') })
    await page.keyboard.press('Escape')
    await prompt.fill('')
    const cancellation = page.waitForResponse(
      (response) =>
        response.url().endsWith('/agent/runs') && response.request().method() === 'POST',
    )
    scenario = 'slow'
    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('取消测试')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const cancelRun = await (await cancellation).json()
    expect(cancelRun.context.plot_revision).toBe(savedPlots.revision + 3)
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
    await expect(page.locator('.conversation')).toContainText('模型服务请求失败')
    await expect(page.locator('.conversation')).not.toContainText('sensitive-test-provider-detail')

    // A2UI: the Agent renders a validated surface; the user's action returns as a new turn.
    scenario = 'ui'
    await prompt.fill('界面测试')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const surface = page.locator('.a2ui-surface[data-surface="pick"]')
    await expect(surface).toContainText('选择观测')
    await expect(surface.locator('.a2-metric-value')).toContainText('6')
    await expect(surface.locator('.a2-bar')).toHaveCount(2)
    expect(
      await surface
        .locator('.a2-bar-fill')
        .evaluateAll((items) => items.map((item) => (item as HTMLElement).style.width)),
    ).toEqual(['100%', '50%'])
    // Act after the run settles; during a run an action is delivered as supplemental input.
    await expect(page.locator('.agent-message.assistant .message-text').last()).toContainText(
      '请选择观测',
    )
    await expect(page.getByRole('button', { name: '取消运行', exact: true })).toHaveCount(0)
    await surface.getByRole('button', { name: 'R01', exact: true }).click()
    await expect(surface.getByRole('button', { name: 'R01', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await page.screenshot({ path: artifact('agentic-a2ui') })
    const action = page.waitForResponse((response) => /\/a2ui\/pick\/actions$/.test(response.url()))
    await surface.getByRole('button', { name: '确认', exact: true }).click()
    const actionRun = await (await action).json()
    expect(actionRun.prompt).toContain('"selected": ["r01"]')
    await expect(page.locator('.user-bubble.action')).toContainText('confirm')
    await expect(page.locator('.agent-message.assistant .message-text').last()).toContainText(
      '已收到选择 R01',
    )
    await page.locator('.panel-tabs [role="tab"][title="进度"]').click()
    await page.screenshot({ path: artifact('agentic-progress') })

    const postedDraftRun = page.waitForResponse((response) =>
      response.url().endsWith('/agent/runs') && response.request().method() === 'POST',
    )
    await prompt.fill('代码草稿测试')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const createdDraftRun = await postedDraftRun
    expect(createdDraftRun.ok()).toBe(true)
    const draftRun = await createdDraftRun.json()
    const change = page.getByRole('region', { name: '代码变更', exact: true })
    await change.getByRole('button', { name: /结果摘要.py/ }).click()
    const diff = change.getByRole('region', { name: '补丁内容', exact: true })
    await expect(diff.locator('[data-line-type="change-addition"][data-line]')).toContainText('print("草稿")')
    await expect(diff.locator('pre[data-diff-type="single"]')).toBeVisible()
    await change.getByRole('button', { name: '打开代码草稿', exact: true }).click()
    const draftPanel = page.getByRole('region', { name: '代码草稿', exact: true })
    const draftBox = draftPanel.getByRole('textbox', { name: '结果摘要.py', exact: true })
    await expect(draftBox).toContainText('print("草稿")')
    await expect(draftPanel.locator('.cm-lineNumbers')).toBeVisible()
    await draftBox.fill('print("人工修改")')
    await draftBox.press('ControlOrMeta+s')
    await expect(draftPanel).toContainText('草稿已保存')
    const draftRoute = '/api/v1/agent/sessions/' + draftRun.conversation_id + '/code-draft'
    const draftFile = await rest(draftRoute + '?path=' + encodeURIComponent('结果摘要.py'))
    expect(draftFile.source).toBe('print("人工修改")')
    await rest(draftRoute, 'PUT', {
      path: draftFile.path, source: 'print("另一窗口的修改")', expected_hash: draftFile.content_hash,
    })
    await draftBox.fill('print("尚未保存")')
    await draftPanel.getByRole('button', { name: '保存草稿', exact: true }).click()
    await expect(draftPanel.getByRole('alert')).toContainText('代码草稿已更新')
    await expect(draftBox).toContainText('print("尚未保存")')
    expect((await rest(draftRoute + '?path=' + encodeURIComponent('结果摘要.py'))).source).toBe('print("另一窗口的修改")')
    await expect(page.getByRole('button', { name: '取消运行', exact: true })).toHaveCount(0)

    // Real project library CRUD and native validation; this path never calls the model.
    await page.getByRole('button', { name: '工具库', exact: true }).click()
    await expect(page.locator('.tool-library')).toBeVisible()
    await expect(page.locator('.library-card').first()).toBeVisible()
    await page.getByRole('button', { name: '添加', exact: true }).click()
    await page.getByRole('menuitem', { name: '项目脚本', exact: true }).click()
    const editor = page.getByRole('dialog', { name: '添加', exact: true })
    await editor
      .getByRole('textbox', { name: '标识名称', exact: true })
      .fill('query_experiment_name')
    await editor.getByRole('textbox', { name: '显示名称', exact: true }).fill('查询实验名称')
    await editor.getByRole('textbox', { name: '描述', exact: true }).fill('读取当前观测所属实验')
    await editor
      .getByRole('textbox', { name: 'Python 脚本', exact: true })
      .fill(
        `import sqlite3\ndef run(parameters, context):\n    with sqlite3.connect(context['database_uri'], uri=True) as db:\n        row = db.execute("SELECT e.name FROM entity o JOIN entity e ON e.id=o.parent_id WHERE o.id=?", (context['observation_id'],)).fetchone()\n    return {'experiment_name': row[0]}\n`,
      )
    await editor.getByRole('button', { name: '验证并保存', exact: true }).click()
    await expect(editor).not.toBeVisible()
    await page
      .getByRole('textbox', { name: '搜索工具、连接或技能', exact: true })
      .fill('查询实验名称')
    // Table rows carry their own enable switch.
    const scriptRow = page.locator('.library-row').filter({ hasText: '查询实验名称' })
    await scriptRow.locator('.y-switch').click()
    await expect(scriptRow).toHaveClass(/inactive/)
    await scriptRow.locator('.y-switch').click()
    await expect(scriptRow).not.toHaveClass(/inactive/)
    await page.locator('.library-card').filter({ hasText: '查询实验名称' }).click()
    const toolDialog = page.getByRole('dialog', { name: '查询实验名称', exact: true })
    await expect(toolDialog).toContainText('query_experiment_name.py')
    await toolDialog.getByRole('button', { name: '编辑', exact: true }).click()
    const editDialog = page.getByRole('dialog', { name: '编辑', exact: true })
    await editDialog
      .getByRole('textbox', { name: '描述', exact: true })
      .fill('按当前观测读取所属实验名称')
    await editDialog.getByRole('button', { name: '验证并保存', exact: true }).click()
    await expect(editDialog).not.toBeVisible()
    await page.locator('.library-card').filter({ hasText: '查询实验名称' }).click()
    await toolDialog.getByRole('button', { name: '停用', exact: true }).click()
    await expect(toolDialog).toContainText('已停用')
    await toolDialog.getByRole('button', { name: '启用', exact: true }).click()
    await expect(toolDialog.getByRole('button', { name: '停用', exact: true })).toBeVisible()
    await toolDialog.locator('.el-dialog__headerbtn').click()
    await expect(toolDialog).not.toBeVisible()
    await page.getByRole('textbox', { name: '搜索工具、连接或技能', exact: true }).fill('')
    await page.screenshot({ path: artifact('tool-library-light') })
    await page
      .getByRole('textbox', { name: '搜索工具、连接或技能', exact: true })
      .fill('查询实验名称')
    await page.locator('.library-card').filter({ hasText: '查询实验名称' }).click()
    await toolDialog.getByRole('button', { name: '删除', exact: true }).click()
    await page.getByRole('alertdialog').getByRole('button', { name: '删除', exact: true }).click()
    await expect(toolDialog).not.toBeVisible()
    await expect(page.locator('.library-empty')).toBeVisible()
    await page.getByRole('textbox', { name: '搜索工具、连接或技能', exact: true }).fill('')
    for (const definition of [
      {
        kind: '技能',
        name: 'observation-review',
        content:
          '---\nname: observation-review\ndescription: 核查观测数据\n---\n\n读取当前观测并核对保存版本。',
      },
      { kind: 'MCP 连接', name: 'metadata_service', content: 'http://127.0.0.1:65530/mcp' },
    ]) {
      await page.getByRole('button', { name: '添加', exact: true }).click()
      await page.getByRole('menuitem', { name: definition.kind, exact: true }).click()
      await editor.getByRole('textbox', { name: '标识名称', exact: true }).fill(definition.name)
      await editor
        .getByRole('textbox', {
          name: definition.kind === '技能' ? 'SKILL.md' : '服务地址',
          exact: true,
        })
        .fill(definition.content)
      await editor.getByRole('button', { name: '保存', exact: true }).click()
      await expect(editor).not.toBeVisible()
      const entry = page.locator('.library-card').filter({ hasText: definition.name })
      await entry.click()
      const details = page.getByRole('dialog', { name: definition.name, exact: true })
      await details.getByRole('button', { name: '编辑', exact: true }).click()
      await editDialog
        .getByRole('textbox', {
          name: definition.kind === '技能' ? 'SKILL.md' : '服务地址',
          exact: true,
        })
        .fill(
          definition.kind === '技能'
            ? definition.content + '\n核查影像数量。'
            : 'http://127.0.0.1:65529/mcp',
        )
      await editDialog.getByRole('button', { name: '保存', exact: true }).click()
      await expect(editDialog).not.toBeVisible()
      await entry.click()
      await details.getByRole('button', { name: '删除', exact: true }).click()
      await page.getByRole('alertdialog').getByRole('button', { name: '删除', exact: true }).click()
      await expect(details).not.toBeVisible()
      await expect(entry).toHaveCount(0)
    }
    await page.getByRole('button', { name: '返回工作台', exact: true }).click()
    await expect(page.locator('.conversation')).toBeVisible()
    expect(errors).toEqual([])
  } finally {
    await app.close()
    server.closeAllConnections()
    await new Promise<void>((done) => server.close(() => done()))
  }
})
