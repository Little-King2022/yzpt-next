import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { execFileSync } from 'node:child_process'

test('timeline cards, RGB previews and selectable saved plots with compound CRS', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-presentation-'))
  const fixture = JSON.parse(
    execFileSync(
      resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
      [resolve('../../backend/tests/create_presentation_fixture.py'), directory],
      {
        env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: resolve('../../backend') },
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    ),
  ) as { settings: string; experiment: string; observations: { id: string; rgb: string }[] }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: fixture.settings,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  const loadedThumbnails: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', (response) => {
    const match = response.url().match(/\/datasets\/([^/]+)\/thumbnail/)
    if (match && response.ok()) loadedThumbnails.push(match[1])
  })
  try {
    await expect(page.locator('.app-shell')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Classic', exact: true })).toBeVisible()
    await expect(page.locator('.startup')).toHaveCount(0)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const entries = page.locator('.observation-timeline-entry')
    await expect(entries).toHaveCount(3)
    for (let index = 0; index < 3; index++) {
      const entry = entries.nth(index)
      const point = await entry.locator('.timeline-dot i').boundingBox()
      const card = await entry.locator('.observation-card').boundingBox()
      expect(Math.abs(point!.x + point!.width / 2 - card!.x - card!.width / 2)).toBeLessThan(1)
      await expect(entry.locator('.timeline-dot span')).toHaveCSS('white-space', 'nowrap')
      const preview = entry.locator('.card-thumb img')
      await expect(preview).toHaveAttribute('src', /^blob:/)
      await expect
        .poll(() => preview.evaluate((image) => (image as HTMLImageElement).naturalWidth))
        .toBeGreaterThan(0)
      expect(loadedThumbnails).toContain(fixture.observations[index].rgb)
    }
    await entries.nth(2).locator('.observation-card').click()
    await page.getByRole('tab', { name: /^地图/ }).first().click()
    const canvas = page.locator('.map-canvas').last()
    await expect(canvas).toBeVisible()
    await expect
      .poll(async () =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().collection.features.length
        }),
      )
      .toBe(1)
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().mapView.resolution ?? Infinity
        }),
      )
      .toBeLessThan(1)
    const bounds = await canvas.boundingBox()
    await canvas.click({ position: { x: bounds!.width / 2, y: bounds!.height / 2 } })
    await expect
      .poll(async () =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().selectedIds.length
        }),
      )
      .toBe(1)
    await expect(page.locator('.plot-code')).toBeVisible()
    await expect(page.locator('.el-message--error')).toHaveCount(0)
    expect(errors).toEqual([])
  } catch (error) {
    await page.screenshot({ path: test.info().outputPath('presentation-failure.png') })
    throw error
  } finally {
    await app.close()
  }
})
