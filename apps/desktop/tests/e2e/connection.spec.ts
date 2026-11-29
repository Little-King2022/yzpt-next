import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { execFileSync } from 'node:child_process'

test('backend requests survive renderer reload and a changed backend port', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-connection-'))
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: directory,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') console.log(message.text())
  })
  try {
    await expect(page.locator('.statusbar')).toContainText('就绪')
    const port = await page.evaluate(async () => {
      const { api } = await import('/src/api/client.ts' as string)
      const client = api()
      const before = await window.yzpt.backend()
      // Retain the actual browser client and a URL across the backend's port/token change.
      Object.assign(window, { connectionFixture: { client, oldUrl: before.baseUrl + '/health' } })
      return Number(new URL(before.baseUrl).port)
    })
    const pid = Number(
      execFileSync(
        'powershell.exe',
        [
          '-NoProfile',
          '-Command',
          `(Get-NetTCPConnection -LocalPort ${port} -State Listen).OwningProcess`,
        ],
        { encoding: 'utf8', windowsHide: true },
      ).trim(),
    )
    expect(pid).toBeGreaterThan(0)
    process.kill(pid)
    await expect
      .poll(
        () =>
          page.evaluate(async () => {
            const fixture = (window as unknown as { connectionFixture: { oldUrl: string } })
              .connectionFixture
            return (await window.yzpt.backend()).baseUrl + '/health' !== fixture.oldUrl
          }),
        { timeout: 45000 },
      )
      .toBe(true)
    await expect(page.locator('.statusbar')).toContainText('就绪')
    const result = await page.evaluate(async () => {
      const { authorizedFetch } = await import('/src/api/client.ts' as string)
      const fixture = (
        window as unknown as {
          connectionFixture: {
            oldUrl: string
            client: { GET(path: string): Promise<{ data?: { status: string } }> }
          }
        }
      ).connectionFixture
      const [oldClient, absoluteUrl] = await Promise.all([
        fixture.client.GET('/health'),
        authorizedFetch(fixture.oldUrl).then((response: Response) => response.json()),
      ])
      return [oldClient.data?.status, absoluteUrl.status]
    })
    expect(result).toEqual(['ready', 'ready'])
    await page.reload()
    await expect(page.locator('.statusbar')).toContainText('就绪')
    await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      for (let index = 0; index < 3; index++) {
        unwrap(await api().GET('/api/v1/settings'))
        unwrap(await api().PUT('/api/v1/settings', { body: { theme: 'light' } }))
        unwrap(await api().POST('/api/v1/crs:resolve', { body: { crs: 'EPSG:32650' } }))
      }
    })
    await expect(page.getByText('后端未连接', { exact: true })).toHaveCount(0)
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
