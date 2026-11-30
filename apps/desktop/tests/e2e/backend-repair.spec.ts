import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { cp, mkdir, mkdtemp, readFile, symlink, writeFile } from 'node:fs/promises'
import { createServer, type ServerResponse } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { serveRecommendations } from './recommendationFixture'

const source = 'backend/app/repair_probe.py'
const selectors = ['tests/test_backend_repair_probe.py']

function answer(response: ServerResponse, tool?: { id: string; name: string; args: object }) {
  const base = { id: 'repair-fixture', created: 1, model: 'fixture' }
  response.writeHead(200, { 'content-type': 'text/event-stream' })
  const chunk = (delta: object, finish_reason: string | null = null) =>
    `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason }] })}\n\n`
  const delta = tool ? { tool_calls: [{ index: 0, id: tool.id, type: 'function',
    function: { name: tool.name, arguments: JSON.stringify(tool.args) } }] } : { content: '已提交修订' }
  response.end(chunk({ role: 'assistant', ...delta }) + chunk({}, tool ? 'tool_calls' : 'stop') + 'data: [DONE]\n\n')
}

test('development backend repair verifies, reconnects, and restores source on failure', async () => {
  test.setTimeout(180_000)
  const projectRoot = resolve('../..')
  const isolated = await mkdtemp(join(tmpdir(), 'yzpt-backend-repair-'))
  const isolatedBackend = join(isolated, 'backend')
  const desktop = join(isolated, 'apps', 'desktop')
  const settings = join(isolated, 'settings')
  const workspace = join(isolated, '中文 项目')
  await mkdir(join(isolatedBackend, 'tests'), { recursive: true })
  await mkdir(desktop, { recursive: true })
  await cp(join(projectRoot, 'backend', 'app'), join(isolatedBackend, 'app'), {
    recursive: true, filter: (path) => !path.split(/[\\/]/).includes('__pycache__'),
  })
  for (const file of ['repair_supervisor.py', 'pyproject.toml'])
    await cp(join(projectRoot, 'backend', file), join(isolatedBackend, file))
  await cp('out', join(desktop, 'out'), { recursive: true })
  await cp('package.json', join(desktop, 'package.json'))
  const directoryLink = process.platform === 'win32' ? 'junction' : 'dir'
  await symlink(resolve('node_modules'), join(desktop, 'node_modules'), directoryLink)
  await symlink(join(projectRoot, 'backend', '.venv'), join(isolatedBackend, '.venv'), directoryLink)
  await symlink(join(projectRoot, 'resources'), join(isolated, 'resources'), directoryLink)
  await writeFile(join(isolated, source), 'VALUE = "original"\n')
  await writeFile(join(isolatedBackend, selectors[0]), [
    'from app.repair_probe import VALUE', '', '',
    'def test_verified_source():', '    assert VALUE == "applied"', '',
  ].join('\n'))

  const repairs = new Map<string, string>()
  // The staging turn's last answer waits for the test, so the UI can be set up before the restart.
  const gates = new Map<string, { opened: Promise<void>; open: () => void }>()
  const gate = (variant: string) => {
    if (!gates.has(variant)) {
      let open = () => {}
      const opened = new Promise<void>((done) => (open = done))
      gates.set(variant, { opened, open })
    }
    return gates.get(variant)!
  }
  const model = createServer(async (request, response) => {
    const buffers: Buffer[] = []
    for await (const chunk of request) buffers.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(buffers).toString('utf8'))
    if (serveRecommendations(body, response)) return
    const messages = body.messages as { role: string; content: string; tool_call_id?: string }[]
    if (!body.stream) {
      response.writeHead(200, { 'content-type': 'application/json' })
      response.end(JSON.stringify({ id: 'title', object: 'chat.completion', created: 1, model: 'fixture',
        choices: [{ index: 0, message: { role: 'assistant', content: '验证后端修订' }, finish_reason: 'stop' }] }))
      return
    }
    if (JSON.stringify(messages).includes('Name this conversation')) return answer(response)
    const variant = messages.some((item) => item.role === 'user' && item.content?.includes('验证失败'))
      ? 'rollback' : 'applied'
    const returned = (id: string) => messages.find((item) => item.role === 'tool' && item.tool_call_id === id)
    if (returned('stage')) {
      repairs.set(variant, JSON.parse(returned('stage')!.content).repair_id)
      await gate(variant).opened
      return answer(response)
    }
    if (returned('write')) return answer(response, { id: 'stage', name: 'stage_backend_repair', args: {
      files: [{ path: source, expected_hash: JSON.parse(returned('write')!.content).content_hash }],
      tests: selectors, reason: '隔离工作区启动验证',
    } })
    if (returned('code')) return answer(response, { id: 'write', name: 'code_write_file', args: {
      path: source, content: `VALUE = "${variant}"\n`,
      expected_hash: JSON.parse(returned('open')!.content).content_hash,
    } })
    if (returned('open')) return answer(response, { id: 'code', name: 'load_capability', args: { id: 'code_workspace' } })
    if (returned('maintenance')) return answer(response, { id: 'open', name: 'open_backend_source', args: { path: source } })
    return answer(response, { id: 'maintenance', name: 'load_capability', args: { id: 'backend_maintenance' } })
  })
  await new Promise<void>((done) => model.listen(0, '127.0.0.1', done))
  const address = model.address() as AddressInfo
  let app: Awaited<ReturnType<typeof electron.launch>> | undefined
  try {
    app = await electron.launch({
      args: [desktop],
      env: {
        ...Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_'))),
        ELECTRON_RENDERER_URL: `http://127.0.0.1:${Number(process.env.YZPT_E2E_PORT || 5173)}`,
        YZPT_USER_DATA: settings,
      },
    })
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30_000 })
    const credentials = () => page.evaluate(() => window.yzpt.backend())
    async function request(path: string, method = 'GET', body?: object) {
      const connection = await credentials()
      return await fetch(connection.baseUrl + path, {
        method,
        headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
      })
    }
    await app.evaluate(({ dialog }, selected) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [selected] })
    }, workspace)
    await page.evaluate(() => window.yzpt.dialogs.open('directory'))
    const created = await request('/api/v1/workspace/create', 'POST', {
      path: workspace, name: '修订测试项目', code: 'REPAIR', region_code: '320682',
    })
    expect(created.ok, await created.text()).toBe(true)
    const configured = await request('/api/v1/agent/profiles', 'PUT', {
      active_profile_id: 'fixture', profiles: [{ id: 'fixture', name: 'Fixture',
        base_url: `http://127.0.0.1:${address.port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
    })
    expect(configured.ok, await configured.text()).toBe(true)
    await page.reload()

    // Everything the restart must neither show nor lose is recorded inside the window.
    await page.evaluate(() => {
      const record = window as unknown as { restartErrors: string[]; restartStages: string[] }
      record.restartErrors = []
      record.restartStages = []
      new MutationObserver(() => {
        for (const node of document.querySelectorAll('.el-message--error, .turn-error, .workspace-loading')) {
          if (node.hasAttribute('data-recorded')) continue
          node.setAttribute('data-recorded', '')
          record.restartErrors.push(node.textContent?.trim() || node.className)
        }
        const stage = document.querySelector('[data-testid="backend-restart"]')?.getAttribute('data-stage')
        if (stage && record.restartStages.at(-1) !== stage) record.restartStages.push(stage)
      }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-stage'] })
    })
    const composer = page.getByRole('textbox', { name: '任务目标' })
    const overlay = page.getByTestId('backend-restart')
    const filesTab = page.locator('[role="tab"][title="文件"]')
    const conversation = () => page.evaluate(async () => {
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      return useAgent().conversationId as string
    })

    async function revise(variant: string, prompt: string, state: string) {
      const before = await credentials()
      await page.locator('.nav-item.new').click()
      await composer.fill(prompt)
      await page.getByRole('button', { name: '发送', exact: true }).click()
      await expect.poll(() => repairs.get(variant), { timeout: 45_000 }).toBeTruthy()
      const id = repairs.get(variant)!
      const opened = await conversation()
      expect(opened).toBeTruthy()
      await composer.fill(`下一步 ${variant}`)
      await filesTab.click()
      await expect(filesTab).toHaveAttribute('aria-selected', 'true')
      await page.evaluate(() => {
        const record = window as unknown as { restartErrors: string[]; restartStages: string[] }
        record.restartErrors.length = record.restartStages.length = 0
      })
      gate(variant).open()
      await expect(overlay).toBeVisible({ timeout: 45_000 })
      await expect(overlay.getByRole('heading', { name: '正在自进化' })).toBeVisible()
      await expect.poll(async () => (await credentials()).token, { timeout: 90_000 }).not.toBe(before.token)
      if (state === 'applied') {
        await expect(overlay).toBeHidden({ timeout: 30_000 })
      } else {
        await expect(overlay).toHaveAttribute('data-stage', 'result', { timeout: 30_000 })
        await expect(overlay.getByRole('heading', { name: '自进化已回滚' })).toBeVisible()
        await overlay.getByRole('button', { name: '返回工作区' }).click()
        await expect(overlay).toBeHidden()
      }
      // The same conversation, panel and draft come back without an error in between.
      const record = await page.evaluate(() => {
        const { restartErrors, restartStages } = window as unknown as { restartErrors: string[]; restartStages: string[] }
        return { restartErrors, restartStages }
      })
      expect(record.restartErrors).toEqual([])
      expect(record.restartStages[0]).toBe('down')
      expect(record.restartStages).toContain('restoring')
      expect(await conversation()).toBe(opened)
      await expect(composer).toHaveValue(`下一步 ${variant}`)
      await expect(filesTab).toHaveAttribute('aria-selected', 'true')
      await expect(page.locator('.agentic-workspace')).toBeVisible()
      const status = await request(`/api/v1/agent/backend-repairs/${id}`)
      expect(status.ok).toBe(true)
      expect((await status.json()).state).toBe(state)
      // The supervisor reported each phase over IPC while the backend was offline.
      await expect.poll(() => page.evaluate(async (repairId) =>
        (await window.yzpt.app.repairs?.())?.find((item) => item.id === repairId)?.phase, id),
      { timeout: 10_000 }).toBe(state)
      expect((await (await request('/health')).json()).workspace).toBe(workspace)
      await expect(page.getByText('后端未连接', { exact: true })).toHaveCount(0)
    }
    await revise('applied', '请修订后端源码并验证通过后重启', 'applied')
    expect(await readFile(join(isolated, source), 'utf8')).toBe('VALUE = "applied"\n')
    await revise('rollback', '请修订后端源码，验证失败时还原', 'rolled_back')
    expect(await readFile(join(isolated, source), 'utf8')).toBe('VALUE = "applied"\n')
  } finally {
    try {
      await app?.close()
    } finally {
      model.closeAllConnections()
      await new Promise<void>((done) => model.close(() => done()))
    }
  }
})
