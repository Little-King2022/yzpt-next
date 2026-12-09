import { expect, test, _electron as electron } from '@playwright/test'
import { once } from 'node:events'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { workbenchWindow } from './workbench-window'

test('starts and stops a real MCP Server from settings', async ({ request }, testInfo) => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-mcp-settings-'))
  const portProbe = createServer()
  portProbe.listen(0, '127.0.0.1')
  await once(portProbe, 'listening')
  const address = portProbe.address()
  if (!address || typeof address === 'string') throw new Error('No TCP port reserved')
  const port = address.port
  const url = `http://127.0.0.1:${port}/mcp`
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
    },
  })

  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await page.keyboard.press('ControlOrMeta+,')
    const settings = page.locator('.settings-dialog')
    await settings.getByRole('tab', { name: 'MCP Server', exact: true }).click()
    const status = settings.getByTestId('mcp-server-status')
    const switchControl = settings.getByTestId('mcp-server-switch')
    const portSettings = settings.getByTestId('mcp-server-port-settings')
    await expect(status).toHaveText('已关闭')
    await expect(switchControl).not.toBeChecked()

    await portSettings.locator('summary').click()
    await portSettings.getByLabel('端口', { exact: true }).fill(String(port))
    await portSettings.getByRole('button', { name: '应用', exact: true }).click()
    await expect(portSettings.getByRole('button', { name: '应用', exact: true })).toBeDisabled()
    await switchControl.click()
    await expect(status).toHaveText('启动失败')

    portProbe.close()
    await once(portProbe, 'close')
    await settings.getByRole('button', { name: '重试', exact: true }).click()
    await expect(status).toHaveText('运行中')
    await expect(switchControl).toBeChecked()
    await expect(settings.getByTestId('mcp-server-url')).toHaveText(url)
    if (await portSettings.getByLabel('端口', { exact: true }).isVisible()) {
      await portSettings.locator('summary').click()
    }
    await page.screenshot({ path: testInfo.outputPath('mcp-server-settings.png'), animations: 'disabled' })

    await page.evaluate(() => {
      const writes: string[] = []
      Object.defineProperty(navigator.clipboard, 'writeText', {
        value: async (text: string) => { writes.push(text) },
      })
      Object.defineProperty(window, 'mcpClipboardWrites', { value: writes })
    })
    await settings.getByRole('button', { name: '复制 JSON', exact: true }).click()
    const copied = await page.evaluate(
      () => (window as Window & { mcpClipboardWrites?: string[] }).mcpClipboardWrites?.[0],
    )
    expect(Boolean(copied)).toBe(true)
    const config = JSON.parse(copied ?? '{}').mcpServers?.yzpt
    expect(config?.url).toBe(url)
    const authorization: string = config?.headers?.Authorization
    expect(/^Bearer \S+$/.test(authorization)).toBe(true)
    const credential = authorization.slice('Bearer '.length)
    const tokenDisplay = settings.getByTestId('mcp-server-token')
    expect((await tokenDisplay.innerText()).includes(credential)).toBe(false)
    await settings.getByRole('button', { name: '显示令牌', exact: true }).click()
    expect((await tokenDisplay.innerText()) === credential).toBe(true)
    await settings.getByRole('button', { name: '隐藏令牌', exact: true }).click()
    expect((await tokenDisplay.innerText()).includes(credential)).toBe(false)

    const requestHeaders = { Accept: 'application/json, text/event-stream' }
    const initialize = {
      jsonrpc: '2.0', id: 1, method: 'initialize',
      params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'desktop-test', version: '1.0.0' } },
    }
    expect((await request.post(url, { headers: requestHeaders, data: initialize })).status()).toBe(401)
    const headers = { ...requestHeaders, Authorization: authorization }
    const handshake = await request.post(url, { headers, data: initialize })
    expect(handshake.ok()).toBe(true)
    const { result } = await handshake.json()
    expect(result.serverInfo.name).toBeTruthy()
    const session = handshake.headers()['mcp-session-id']
    const negotiatedHeaders = {
      ...headers,
      'MCP-Protocol-Version': result.protocolVersion,
      ...(session ? { 'Mcp-Session-Id': session } : {}),
    }
    await request.post(url, {
      headers: negotiatedHeaders,
      data: { jsonrpc: '2.0', method: 'notifications/initialized' },
    })
    const catalog = await request.post(url, {
      headers: negotiatedHeaders,
      data: { jsonrpc: '2.0', id: 2, method: 'tools/list' },
    })
    expect(catalog.ok()).toBe(true)
    const tools: { name: string }[] = (await catalog.json()).result.tools
    expect(tools.map((tool) => tool.name)).toContain('read_workspace_binding')
    expect(tools.map((tool) => tool.name)).not.toContain('submit_native_job')
    const capabilities = await request.post(url, {
      headers: negotiatedHeaders,
      data: {
        jsonrpc: '2.0', id: 3, method: 'tools/call',
        params: { name: 'discover_capabilities', arguments: {} },
      },
    })
    expect(capabilities.ok()).toBe(true)
    const resultBody = (await capabilities.json()).result
    expect(!resultBody.isError && JSON.stringify(resultBody).includes('read_workspace_binding')).toBe(true)

    await switchControl.click()
    await expect(status).toHaveText('已关闭')
    await expect(request.post(url, { headers, data: initialize, timeout: 1500 })).rejects.toThrow()
  } finally {
    if (portProbe.listening) portProbe.close()
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})
