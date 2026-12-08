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
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const picker = page.getByRole('button', { name: '底图', exact: true })
  const menu = page.getByRole('menu', { name: '底图', exact: true })
  const choose = async (name: string) => {
    await picker.click()
    await menu.getByRole('menuitemradio', { name, exact: true }).click()
    await expect(menu).toBeHidden()
  }
  const expectSelected = async (name: string) => {
    await picker.click()
    await expect(menu.getByRole('menuitemradio', { name, exact: true })).toBeChecked()
    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()
    await expect(picker).toBeFocused()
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
    await page.getByRole('option', { name: /320682.*如皋市/ }).click()
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await page.locator('.context-panel').getByRole('tab', { name: '地图', exact: true }).click()
    await expect(
      page.locator('.map-controls').getByRole('button', { name: '底图', exact: true }),
    ).toBeVisible()
    await expect(page.getByRole('combobox', { name: '底图', exact: true })).toHaveCount(0)
    await expectSelected('无底图')
    await picker.press('Enter')
    await expect(menu).toBeVisible()
    await page.keyboard.press('End')
    await expect(
      menu.getByRole('menuitemradio', { name: '高德卫星与路网', exact: true }),
    ).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()
    await picker.click()
    await page.locator('.map-canvas:visible').click({ position: { x: 20, y: 20 } })
    await expect(menu).toBeHidden()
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
    const controls = await page.locator('.map-controls:visible').boundingBox()
    const credit = await page.locator('.map-basemap-credit:visible').boundingBox()
    expect(controls).not.toBeNull()
    expect(credit).not.toBeNull()
    expect(controls!.y + controls!.height).toBeLessThanOrEqual(credit!.y)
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
    await expectSelected('高德卫星与路网')
    await page.reload()
    await page.getByRole('tab', { name: '地图', exact: true }).click()
    await expectSelected('高德卫星与路网')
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
