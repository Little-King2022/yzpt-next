import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, readFile, realpath } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('office tools deliver real files with preview and desktop actions in conversation', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-office-'))
  const workspace = join(directory, '中文 办公工作区 #100%')
  await mkdir(workspace)
  const server = createServer(async (request, response) => {
    let raw = ''
    for await (const chunk of request) raw += chunk
    const body = JSON.parse(raw)
    const messages = body.messages as { role: string; name?: string; content?: string }[]
    const outputs = messages.filter((message) => message.role === 'tool')
    const published = outputs.filter(
      (message) =>
        message.content?.includes('"kind"') && message.content.includes('office_document'),
    ).length
    const tools =
      body.tools?.map((tool: { function: { name: string } }) => tool.function.name) || []
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    const chunk = (delta: object, finish: string | null = null) =>
      `data: ${JSON.stringify({ id: 'office', object: 'chat.completion.chunk', created: 1, model: 'fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`
    // Titles use the same local provider fixture, but have no office tools.
    if (!tools.length || published >= 3) {
      response.end(
        chunk({ role: 'assistant', content: '办公文档已生成，可预览和打开。' }) +
          chunk({}, 'stop') +
          'data: [DONE]\n\n',
      )
      return
    }
    const loaded = tools.includes('create_office_document')
    const format = ['docx', 'xlsx', 'pdf'][published]
    const name = loaded ? 'create_office_document' : 'load_capability'
    const args = loaded
      ? {
          document: {
            name: `小麦观测记录.${format}`,
            format,
            title: '小麦观测记录',
            sections: [
              {
                heading: '田间记录',
                paragraphs: ['中文办公文档验收'],
                headers: ['小区', '覆盖度'],
                rows: [
                  ['P001', 0],
                  ['P002', 0.78],
                ],
              },
            ],
          },
        }
      : { id: 'office_documents' }
    response.end(
      chunk({
        role: 'assistant',
        tool_calls: [
          {
            index: 0,
            id: `office-${outputs.length}`,
            type: 'function',
            function: { name, arguments: JSON.stringify(args) },
          },
        ],
      }) +
        chunk({}, 'tool_calls') +
        'data: [DONE]\n\n',
    )
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing provider port')
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  try {
    const page = await workbenchWindow(app)
    const errors: string[] = []
    page.on('console', (message) => {
      if (message.type() === 'warning' || message.type() === 'error')
        console.log('office preview:', message.text())
    })
    page.on('pageerror', (error) => errors.push(error.message))
    await page.route(/^https?:\/\/(?!127\.0\.0\.1:)/, (route) => route.abort())
    await expect(page.locator('.launcher-tile.primary')).toBeVisible()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    await page.evaluate(async (port) => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      unwrap(
        await api().PUT('/api/v1/agent/profiles', {
          body: {
            active_profile_id: 'fixture',
            profiles: [{ id: 'fixture', name: 'Fixture', provider: 'openai-compatible',
              base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
          },
        }),
      )
    }, address.port)
    await page.reload()
    await expect(page.locator('.conversation')).toBeVisible()
    await page
      .getByRole('textbox', { name: '任务目标', exact: true })
      .fill('生成小麦观测记录的 Word、Excel 和 PDF')
    await expect(page.getByRole('button', { name: '发送', exact: true })).toBeEnabled()
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const cards = page.locator('.turn .office-artifact')
    await expect(cards).toHaveCount(3, { timeout: 60000 })
    const word = cards.filter({ hasText: '小麦观测记录.docx' })
    await word.getByRole('button', { name: '预览', exact: true }).click()
    await expect(page.locator('.vue-office-docx')).toContainText('中文办公文档验收')
    await cards
      .filter({ hasText: '小麦观测记录.xlsx' })
      .getByRole('button', { name: '预览', exact: true })
      .click()
    await expect(page.locator('.vue-office-excel canvas')).toBeVisible()
    await expect(page.locator('.x-spreadsheet-bottombar li').first()).toHaveText('田间记录')
    await cards
      .filter({ hasText: '小麦观测记录.pdf' })
      .getByRole('button', { name: '预览', exact: true })
      .click()
    await expect(page.locator('.pdfViewer .page')).toHaveCount(1)
    await page.screenshot({ path: '../../artifacts/office-pdf-debug.png' })
    const cmap = await page.request.get(
      `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}/pdfjs/cmaps/UniGB-UCS2-H.bcmap`,
    )
    expect(cmap.headers()['content-type']).not.toContain('text/html')
    await expect(page.locator('.pdfViewer .textLayer')).toContainText('小麦观测记录')
    const saved = join(directory, '保存的副本.docx')
    await app.evaluate(({ shell, dialog }, saved) => {
      const calls: { action: string; path: string }[] = []
      ;(globalThis as unknown as { officeCalls: typeof calls }).officeCalls = calls
      shell.openPath = async (path) => {
        calls.push({ action: 'open', path })
        return ''
      }
      shell.showItemInFolder = (path) => {
        calls.push({ action: 'show', path })
      }
      dialog.showSaveDialog = async () => ({ canceled: false, filePath: saved })
    }, saved)
    for (const label of ['使用默认应用打开', '在资源管理器中显示', '另存为']) {
      await word.getByRole('button', { name: '文档操作', exact: true }).click()
      await page.getByRole('menuitem', { name: label, exact: true }).click()
      await expect(page.getByRole('menuitem', { name: label, exact: true })).not.toBeVisible()
    }
    await expect
      .poll(async () => (await readFile(saved).catch(() => Buffer.alloc(0))).length)
      .toBeGreaterThan(1000)
    await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      const workspace = unwrap(await api().GET('/api/v1/workspace'))
      const snapshot = unwrap(await api().GET('/api/v1/agent/snapshot'))
      const reference = snapshot.artifacts.find((item: { path_rel?: string }) =>
        item.path_rel?.endsWith('.docx'),
      )?.path_rel
      if (!workspace.path || !reference) throw new Error('Missing workspace result')
      await window.yzpt.shell.showResult(workspace.path, reference.replaceAll('/', '\\'))
    })
    const calls = await app.evaluate(
      () =>
        (globalThis as unknown as { officeCalls: { action: string; path: string }[] }).officeCalls,
    )
    const resolvedWorkspace = await realpath(workspace)
    expect(calls.map((call) => call.action)).toEqual(['open', 'show', 'show'])
    expect(
      calls.every((call) => call.path.startsWith(resolvedWorkspace) && call.path.endsWith('.docx')),
    ).toBe(true)
    await word.getByRole('button', { name: '文档操作', exact: true }).click()
    await expect(
      page.getByRole('menuitem', { name: '使用默认应用打开', exact: true }),
    ).toBeVisible()
    await page.screenshot({
      path: '../../artifacts/office-artifacts-desktop.png',
      animations: 'disabled',
    })
    await page.keyboard.press('Escape')
    await page.reload()
    await page.locator('.agentic-sidebar .entry-open').first().click()
    await expect(page.locator('.turn .office-artifact')).toHaveCount(3)
    expect(errors).toEqual([])
  } finally {
    await app.close()
    await new Promise<void>((done) => server.close(() => done()))
  }
})
