import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'

test('developer mode: toggle, panel tabs, logs and DevTools', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-developer-'))
  const port = Number(process.env.YZPT_E2E_PORT || 5173)
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${port}`,
      YZPT_USER_DATA: join(directory, '中文 设置'),
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await expect(page.getByTestId('developer-title')).toHaveCount(0)
    await page.keyboard.press('ControlOrMeta+Shift+D')
    await expect(page.getByTestId('developer-panel')).toHaveCount(0)
    // DevTools stay locked until developer mode is on.
    expect(await page.evaluate(() => window.yzpt.dev!.toggleTools())).toBe(false)

    await page.keyboard.press('ControlOrMeta+,')
    await page.locator('.settings-dialog').getByRole('tab', { name: '通用', exact: true }).click()
    await page.getByTestId('developer-mode').click()
    await page.getByTestId('developer-open').click()
    const panel = page.getByTestId('developer-panel')
    await expect(panel).toBeVisible()
    await expect(page.locator('.settings-dialog')).toHaveCount(0)

    await panel.getByRole('tab', { name: '后端日志' }).click()
    await expect(panel.getByTestId('dev-log-lines')).toBeVisible()
    await panel.getByRole('tab', { name: '主进程日志' }).click()
    await expect(panel.locator('.dev-file')).toContainText('main.log')
    await panel.getByRole('tab', { name: '运行环境' }).click()
    await expect(panel.locator('.dev-env')).toContainText('Electron')
    await expect(panel.locator('.dev-env')).toContainText('中文 设置')
    await panel.getByRole('tab', { name: 'Agentic 日志' }).click()
    await expect(panel.getByTestId('dev-run-list')).toBeVisible()

    await panel.getByTestId('dev-tools').click()
    await expect
      .poll(() =>
        app.evaluate(({ BrowserWindow }) =>
          BrowserWindow.getAllWindows()[0].webContents.isDevToolsOpened(),
        ),
      )
      .toBe(true)
    await panel.getByTestId('dev-tools').click()
    await expect
      .poll(() =>
        app.evaluate(({ BrowserWindow }) =>
          BrowserWindow.getAllWindows()[0].webContents.isDevToolsOpened(),
        ),
      )
      .toBe(false)

    await page.keyboard.press('Escape')
    await expect(panel).toHaveCount(0)
    await page.keyboard.press('ControlOrMeta+Shift+D')
    await expect(panel).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('developer-title')).toBeVisible()

    // The choice persists across a reload.
    await page.reload()
    await expect(page.getByTestId('developer-title')).toBeVisible({ timeout: 30000 })
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})

test('developer mode: session id, turn usage, run log and detached window', async () => {
  test.setTimeout(180000)
  // Local OpenAI-compatible fixture: protocol only, not real model behaviour.
  const server = createServer(async (request, response) => {
    const buffers: Buffer[] = []
    for await (const chunk of request) buffers.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(buffers).toString('utf8') || '{}')
    const usage = { prompt_tokens: 1200, completion_tokens: 34, total_tokens: 1234 }
    if (!body.stream) {
      response.writeHead(200, { 'content-type': 'application/json' })
      response.end(
        JSON.stringify({
          id: 'fixture',
          object: 'chat.completion',
          created: 1,
          model: 'developer-fixture',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: '开发者核查' },
              finish_reason: 'stop',
            },
          ],
          usage,
        }),
      )
      return
    }
    response.writeHead(200, { 'content-type': 'text/event-stream' })
    const event = (value: object) => `data: ${JSON.stringify(value)}\n\n`
    const chunk = (delta: object, finish: string | null = null) =>
      event({
        id: 'fixture',
        object: 'chat.completion.chunk',
        created: 1,
        model: 'developer-fixture',
        choices: [{ index: 0, delta, finish_reason: finish }],
      })
    response.end(
      chunk({ role: 'assistant', content: '开发者回答' }) +
        chunk({}, 'stop') +
        event({
          id: 'fixture',
          object: 'chat.completion.chunk',
          created: 1,
          model: 'developer-fixture',
          choices: [],
          usage,
        }) +
        'data: [DONE]\n\n',
    )
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const address = server.address() as AddressInfo
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-developer-run-'))
  const port = Number(process.env.YZPT_E2E_PORT || 5173)
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${port}`,
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const clipboard = () => app.evaluate(({ clipboard }) => clipboard.readText())
  try {
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    const credentials = await page.evaluate(() => window.yzpt.backend())
    const configured = await fetch(credentials.baseUrl + '/api/v1/agent/profiles', {
      method: 'PUT',
      headers: { Authorization: `Bearer ${credentials.token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        active_profile_id: 'fixture',
        profiles: [{ id: 'fixture', name: 'Fixture', base_url: `http://127.0.0.1:${address.port}/v1`,
          selected_model_id: 'developer-fixture', models: [{ model_id: 'developer-fixture' }] }],
      }),
    })
    expect(configured.ok).toBe(true)
    await page.evaluate(() => localStorage.setItem('yzpt.developer', '1'))
    await page.reload()
    await expect(page.getByTestId('developer-title')).toBeVisible({ timeout: 30000 })

    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('开发者模式核查')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const meta = page.getByTestId('dev-turn-meta')
    await expect(meta).toBeVisible({ timeout: 60000 })
    await expect(page.locator('.conversation .pane-header .status-tag.completed')).toBeVisible({
      timeout: 60000,
    })
    const run = await page.locator('.turn[data-run]').first().getAttribute('data-run')
    const session = (await meta.locator('.dev-turn-session').textContent())!.trim()
    expect(session).toMatch(/^[A-Za-z0-9_-]+$/)
    await expect(page.getByTestId('dev-turn-tokens')).toContainText('1.23K')

    await page.getByTestId('dev-copy-session').click()
    await expect.poll(clipboard).toBe(session)
    await app.evaluate(({ clipboard }) => clipboard.writeText(''))
    await page
      .locator(`.conversation-entry .entry-open[data-row="${session}"]`)
      .click({ button: 'right' })
    await page.locator('.context-menu').getByText('复制 Session ID').click()
    await expect.poll(clipboard).toBe(session)

    await page.getByTestId('dev-open-run-log').click()
    const panel = page.getByTestId('developer-panel')
    await expect(panel.locator('.dev-run.active')).toBeVisible()
    await expect(panel.locator('.dev-run-meta')).toContainText(run!)
    await expect(panel.getByTestId('dev-event-list')).toContainText('agent.finished')

    const opened = app.waitForEvent('window')
    await panel.getByTestId('dev-detach').click()
    const detached = await opened
    await expect(panel).toHaveCount(0)
    await expect(detached.getByTestId('developer-window')).toBeVisible()
    await expect(detached.locator('.dev-run-meta')).toContainText(run!)
    await expect(detached.getByTestId('dev-event-list')).toContainText('agent.finished')
    await detached.getByRole('tab', { name: '后端日志' }).click()
    await expect(detached.getByTestId('dev-log-lines')).toBeVisible()

    // While detached, inspect actions and the shortcut go to the window instead of a dialog.
    await page.getByTestId('dev-open-run-log').click()
    await expect(detached.getByRole('tab', { name: 'Agentic 日志' })).toHaveAttribute(
      'data-state',
      'active',
    )
    await page.keyboard.press('ControlOrMeta+Shift+D')
    await expect(page.getByTestId('developer-panel')).toHaveCount(0)
    await detached.close()
    await expect.poll(() => app.windows().length).toBe(1)
    await page.keyboard.press('ControlOrMeta+Shift+D')
    await expect(page.getByTestId('developer-panel')).toBeVisible()
    expect(errors).toEqual([])
  } finally {
    await app.close()
    server.close()
  }
})
