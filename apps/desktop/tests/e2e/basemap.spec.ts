import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('real AMap tiles, shared modes, persistence and network recovery', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-basemap-'))
  const workspace = join(directory, '中文 底图项目')
  await mkdir(workspace)
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const choose = async (name: string) => {
    await page.getByRole('combobox', { name: '数字底图', exact: true }).click()
    await page.getByRole('option', { name, exact: true }).click()
  }
  try {
    await expect(page.locator('.agentic-workspace.home')).toBeVisible({ timeout: 30000 })
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await page.getByRole('button', { name: '地图', exact: true }).click()
    const picker = page.getByRole('combobox', { name: '数字底图', exact: true })
    await expect(picker).toHaveText('无底图')
    const roadTile = page.waitForResponse(
      (response) =>
        response.url().includes('autonavi.com/appmaptile') &&
        response.url().includes('style=7') &&
        response.ok(),
    )
    await choose('高德地图')
    await roadTile
    await expect(page.locator('.map-canvas')).toHaveAttribute('aria-busy', 'false')
    await expect(page.locator('.map-empty')).toHaveCount(0)
    const satelliteTile = page.waitForResponse(
      (response) => response.url().includes('style=6') && response.ok(),
    )
    await choose('高德卫星')
    await satelliteTile
    const labelTile = page.waitForResponse(
      (response) => response.url().includes('style=8') && response.ok(),
    )
    await choose('高德卫星与路网')
    await labelTile
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await page.getByRole('tab', { name: '地图', exact: true }).click()
    await expect(picker).toHaveText('高德卫星与路网')
    await page.reload()
    await page.getByRole('tab', { name: '地图', exact: true }).click()
    await expect(picker).toHaveText('高德卫星与路网')
    await choose('无底图')
    await page.route('https://*.is.autonavi.com/**', (route) => route.abort())
    await choose('高德地图')
    await expect(page.locator('.map-pill[role="status"]')).toContainText('高德底图加载失败')
    await page.unroute('https://*.is.autonavi.com/**')
    const recovered = page.waitForResponse(
      (response) => response.url().includes('style=7') && response.ok(),
    )
    await page.getByRole('button', { name: '重试', exact: true }).click()
    await recovered
    await expect(page.locator('.map-canvas')).toHaveAttribute('aria-busy', 'false')
    await expect(page.getByText('高德底图加载失败', { exact: true })).toHaveCount(0)
    await page.screenshot({ path: resolve('../../artifacts/basemap-classic.png') })
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
