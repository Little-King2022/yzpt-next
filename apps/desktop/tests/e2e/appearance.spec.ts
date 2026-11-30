import { test, expect, _electron as electron, type Page } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

// YZPT_E2E_REVIEW=1 additionally captures each style for visual review.
const review = !!process.env.YZPT_E2E_REVIEW
const shot = (page: Page, style: string, name: string) =>
  review
    ? page.screenshot({ path: `../../artifacts/styles/${style}/review-${name}.png` })
    : undefined

test('appearance: style, theme and fonts switch, persist and reach every workspace', async () => {
  test.setTimeout(240000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-appearance-'))
  const workspace = join(directory, '中文 外观项目')
  await mkdir(workspace)
  const image = join(directory, '中文 外观影像.tif')
  execFileSync(
    resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
    [resolve('../../backend/tests/create_fixture.py'), image],
    { env: { ...process.env, PYTHONUTF8: '1' } },
  )
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: join(directory, 'settings'),
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const root = page.locator('html')
  try {
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await expect(root).toHaveAttribute('data-style', 'mineral')
    await expect(root).toHaveAttribute('data-composer-glass', 'on')
    // Ctrl+, toggles the one settings window; text fields get the edit menu on right-click.
    await page.keyboard.press('ControlOrMeta+,')
    await expect(page.locator('.settings-dialog')).toBeVisible()
    await page.locator('.settings-dialog').getByRole('tab', { name: '记忆', exact: true }).click()
    const search = page.getByRole('textbox', { name: '搜索记忆', exact: true })
    await search.fill('小区')
    await search.click({ button: 'right' })
    await page.getByRole('menuitem', { name: /全选/ }).click()
    await expect(page.locator('.settings-dialog')).toBeVisible()
    await expect.poll(() => search.evaluate((node: HTMLInputElement) => node.selectionEnd)).toBe(2)
    await search.click({ button: 'right' })
    await expect(page.getByRole('menuitem', { name: /粘贴/ })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.locator('.context-menu')).toHaveCount(0)
    await expect(page.locator('.settings-dialog')).toBeVisible()
    await search.fill('')
    await page.keyboard.press('ControlOrMeta+,')
    await expect(page.locator('.settings-dialog')).toHaveCount(0)

    // Settings → appearance: style, conversation font and theme apply immediately.
    await page.getByRole('button', { name: '设置', exact: true }).click()
    const settings = page.locator('.settings-dialog')
    await settings.getByRole('tab', { name: '外观', exact: true }).click()
    await settings.getByRole('radio', { name: '墨绿侧栏' }).click()
    await expect(root).toHaveAttribute('data-style', 'ink')
    const conversationFonts = settings.getByRole('radiogroup', { name: '对话字体' })
    await conversationFonts.getByRole('radio', { name: /霞鹜文楷/ }).click()
    await expect(root).toHaveAttribute('data-chat-font', 'script')
    const interfaceFonts = settings.getByRole('radiogroup', { name: '界面字体' })
    await interfaceFonts.getByRole('radio', { name: /思源宋体/ }).click()
    await expect(root).toHaveAttribute('data-ui-font', 'serif')
    const family = await page.evaluate(() => getComputedStyle(document.body).fontFamily)
    expect(family).toContain('Noto Serif SC Variable')
    await expect
      .poll(() =>
        page.evaluate(() => document.fonts.check("16px 'Noto Serif SC Variable'", '表型')),
      )
      .toBe(true)
    // The ink rail is dark: sidebar text must resolve to the rail palette.
    const rail = await page
      .locator('.agentic-sidebar')
      .evaluate((node) => getComputedStyle(node).backgroundColor)
    expect(rail).toBe('rgb(21, 48, 42)')
    await settings.getByRole('button', { name: '深色', exact: true }).click()
    await expect(root).toHaveAttribute('data-theme', 'dark')
    await settings.getByRole('button', { name: '浅色', exact: true }).click()
    await expect(root).toHaveAttribute('data-theme', 'light')
    // Composer frosted glass: toggle off/on and adjust transparency; persists across reload.
    const glassCard = settings.getByTestId('appearance-composer-glass')
    await expect(glassCard).toBeVisible()
    const glassSwitch = glassCard.getByRole('switch', { name: '透明毛玻璃', exact: true })
    await expect(glassSwitch).toHaveAttribute('aria-checked', 'true')
    await glassSwitch.click()
    await expect(root).toHaveAttribute('data-composer-glass', 'off')
    await glassSwitch.click()
    await expect(root).toHaveAttribute('data-composer-glass', 'on')
    const transparencySlider = glassCard.getByRole('slider', { name: '透明度', exact: true })
    await transparencySlider.focus()
    await page.keyboard.press('ArrowRight')
    await expect
      .poll(() =>
        page.evaluate(() =>
          document.documentElement.style.getPropertyValue('--yz-composer-fill').trim(),
        ),
      )
      .toBe('65%')
    await page.keyboard.press('Escape')

    // Persisted in backend preferences, not only in the per-window cache.
    await page.evaluate(() => localStorage.removeItem('yzpt.appearance'))
    await page.reload()
    await expect(page.locator('.agentic-workspace.home')).toBeVisible()
    await expect(root).toHaveAttribute('data-style', 'ink')
    await expect(root).toHaveAttribute('data-ui-font', 'serif')
    await expect(root).toHaveAttribute('data-chat-font', 'script')
    await expect(root).toHaveAttribute('data-composer-glass', 'on')
    await expect
      .poll(() =>
        page.evaluate(() =>
          document.documentElement.style.getPropertyValue('--yz-composer-fill').trim(),
        ),
      )
      .toBe('65%')

    // Seed a project with imagery and plots for the workspace views.
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, workspace)
    await page.locator('.launcher-tile.primary').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: '选择', exact: true }).click()
    await dialog.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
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
      expect(response.ok).toBe(true)
      return response.json()
    }
    const experiment = await rest('/api/v1/experiments', 'POST', { code: 'T01', name: '外观实验' })
    const sensors = await rest('/api/v1/sensors')
    const observation = await rest('/api/v1/observations', 'POST', {
      experiment_id: experiment.id,
      code: 'R01',
      name: '拔节期',
      observed_at: '2026-11-16T00:00:00Z',
      sensor_profile_id: sensors[0].id,
    })
    // Imports only accept paths granted through the native file dialog.
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, image)
    await page.evaluate(() => window.yzpt.dialogs.open('raster'))
    const job = await rest('/api/v1/datasets:import', 'POST', {
      path: image,
      observation_id: observation.id,
      kind: 'raster',
    })
    await expect
      .poll(
        async () =>
          ((await rest('/api/v1/jobs')) as { id: string; state: string }[]).find(
            (item) => item.id === job.id,
          )?.state,
        { timeout: 60000 },
      )
      .toBe('succeeded')
    await page.reload()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    await page.evaluate(async (id) => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().openObservation(id)
    }, observation.id)

    for (const style of ['mineral', 'ink', 'graphite'] as const) {
      await page.evaluate(async (value) => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        await useWorkbench().setAppearance({ style: value, uiFont: 'system', chatFont: 'inherit' })
      }, style)
      await expect(root).toHaveAttribute('data-style', style)
      await page.getByRole('button', { name: 'Agentic', exact: true }).click()
      await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
      await shot(page, style, 'agentic')
      await page.getByRole('button', { name: 'Classic', exact: true }).click()
      await expect(page.locator('.ribbon')).toBeVisible()
      await shot(page, style, 'classic')
      if (review) {
        await page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          useWorkbench().openDocument('overview')
        })
        await expect(page.locator('.overview .kpi-row')).toBeVisible()
        await shot(page, style, 'overview')
      }
      await page.getByRole('button', { name: 'Agentic', exact: true }).click()
      await page.getByRole('button', { name: '设置', exact: true }).click()
      await settings.getByRole('tab', { name: '外观', exact: true }).click()
      await shot(page, style, 'settings')
      await page.keyboard.press('Escape')
    }
    if (review) {
      await page.keyboard.press('ControlOrMeta+,')
      for (const [tab, name] of [
        ['模型', 'settings-model'],
        ['记忆', 'settings-memory'],
        ['通用', 'settings-general'],
        ['关于', 'settings-about'],
      ]) {
        await settings.getByRole('tab', { name: tab, exact: true }).click()
        await shot(page, 'graphite', name)
      }
      await page.keyboard.press('Escape')
    }
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
