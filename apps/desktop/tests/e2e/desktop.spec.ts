// SPDX-License-Identifier: AGPL-3.0-only
import { test, expect, _electron as electron } from '@playwright/test'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

test('workspace → observation → template → edit → save → reopen', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-e2e-'))
  const workspace = join(directory, '中文 项目')
  await mkdir(workspace)
  const launch = () =>
    electron.launch({
      args: [resolve('.')],
      env: {
        ...process.env,
        ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
        YZPT_USER_DATA: join(directory, 'app-settings'),
      },
    })
  let app = await launch()
  const page = await app.firstWindow()
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', async (response) => {
    if (response.status() >= 400 && response.url().includes('/api/'))
      console.log(response.status(), response.url(), await response.text())
  })
  try {
    await expect(page.getByText('后端未连接', { exact: true })).toHaveCount(0)
    await expect(page.locator('.project-root')).toHaveCount(0)
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page
      .locator('.ribbon-content')
      .getByRole('button', { name: '新建项目', exact: true })
      .click()
    const modal = page.getByRole('dialog')
    await modal.getByRole('button', { name: '选择', exact: true }).click()
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('育种验证项目')
    await modal.getByRole('textbox', { name: '区划码', exact: true }).fill('320682')
    await modal.getByRole('button', { name: '保存', exact: true }).click()
    await expect(modal).not.toBeVisible()
    await page
      .locator('.ribbon-content')
      .getByRole('button', { name: '新建实验', exact: true })
      .click()
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('验证实验')
    await modal.getByRole('button', { name: '保存', exact: true }).click()
    await expect(modal).not.toBeVisible()
    await page
      .locator('.ribbon-content')
      .getByRole('button', { name: '新建观测', exact: true })
      .click()
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('验证观测')
    await modal.getByRole('button', { name: '保存', exact: true }).click()
    await expect(modal).not.toBeVisible()
    const image = join(directory, '中文 测试影像.tif')
    execFileSync(
      resolve('../../backend/.venv/Scripts/python.exe'),
      [resolve('../../backend/tests/create_fixture.py'), image],
      { env: { ...process.env, PYTHONUTF8: '1' } },
    )
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, image)
    const tiles: number[] = []
    page.on('response', (response) => {
      if (response.url().includes('/tiles/')) tiles.push(response.status())
    })
    await page
      .locator('.ribbon-content')
      .getByRole('button', { name: '导入影像', exact: true })
      .click()
    await expect(page.locator('.task-table .succeeded')).toBeVisible()
    await page.getByRole('button', { name: '图层', exact: true }).click()
    await page.locator('.layer-name').getByText('中文 测试影像', { exact: true }).click()
    await expect.poll(() => tiles.filter((status) => status === 200).length).toBeGreaterThan(0)
    await page.getByRole('tab', { name: '数字小区', exact: true }).click()
    await page.getByRole('button', { name: '新建数字小区', exact: true }).click()
    await modal.getByRole('button', { name: '保存', exact: true }).click()
    await expect(page.locator('.pending-bar')).toBeVisible()
    await page.getByRole('button', { name: '并入小区', exact: true }).click()
    await expect(page.locator('.pending-bar')).not.toBeVisible()
    await page.keyboard.press('Control+s')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '属性表', exact: true }).click()
    await expect(page.getByText('320682T01F01P001', { exact: true })).toBeVisible()
    await page.getByRole('gridcell', { name: '1-1', exact: true }).dblclick()
    const editor = page.locator('.ag-cell-inline-editing input')
    await editor.fill('修订小区')
    await editor.press('Enter')
    await expect(page.getByRole('gridcell', { name: '修订小区', exact: true })).toBeVisible()
    await page.keyboard.press('Control+z')
    await expect(page.getByRole('gridcell', { name: '1-1', exact: true })).toBeVisible()
    await page.keyboard.press('Control+y')
    await expect(page.getByRole('gridcell', { name: '修订小区', exact: true })).toBeVisible()
    const saved = page.waitForResponse(
      (response) => response.url().includes('/plots:batch') && response.status() === 200,
    )
    await page.keyboard.press('Control+s')
    await saved
    await page.locator('.ag-header-select-all input').check()
    await expect(page.locator('.context-actions')).toContainText('12 已选择')
    await page.locator('.ag-header-select-all input').uncheck()
    await expect(page.locator('.el-message')).toHaveCount(0)
    for (const [width, height] of [
      [1366, 768],
      [1920, 1080],
    ]) {
      await app.evaluate(
        ({ BrowserWindow }, dimensions) => {
          BrowserWindow.getAllWindows()[0].setSize(dimensions[0], dimensions[1])
        },
        [width, height],
      )
      await page.screenshot({ path: `../../artifacts/desktop-${width}-light.png` })
    }
    await page
      .locator('.quick-access')
      .getByRole('button', { name: '切换主题', exact: true })
      .click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.screenshot({ path: '../../artifacts/desktop-dark.png' })
    await page.reload()
    await expect(page.getByText('320682T01F01P001', { exact: true })).toBeVisible()
    const before = await page.evaluate(() => window.yzpt.backend())
    const backendPort = Number(new URL(before.baseUrl).port)
    const backendPid = Number(
      execFileSync(
        'powershell.exe',
        [
          '-NoProfile',
          '-Command',
          `(Get-NetTCPConnection -LocalPort ${backendPort} -State Listen).OwningProcess`,
        ],
        { encoding: 'utf8', windowsHide: true },
      ).trim(),
    )
    expect(backendPid).toBeGreaterThan(0)
    process.kill(backendPid)
    await expect
      .poll(
        async () => (await page.evaluate(() => window.yzpt.backend())).baseUrl !== before.baseUrl,
        { timeout: 45000 },
      )
      .toBe(true)
    await expect(page.getByText('后端未连接', { exact: true })).toHaveCount(0)
    await expect(page.getByText('320682T01F01P001', { exact: true })).toBeVisible()
    expect(errors).toEqual([])
    await app.close()
    app = await launch()
    const reopened = await app.firstWindow()
    await expect(reopened.getByText('320682T01F01P001', { exact: true })).toBeVisible()
  } finally {
    await app.close()
  }
})

