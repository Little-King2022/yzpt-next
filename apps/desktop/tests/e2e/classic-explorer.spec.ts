import { test, expect, _electron as electron, type Locator, type Page } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

/** Drag one explorer row onto another row's upper or lower half with real pointer events. */
async function drag(page: Page, source: Locator, target: Locator, where: 'above' | 'below') {
  const from = (await source.boundingBox())!,
    to = (await target.boundingBox())!
  await page.mouse.move(from.x + from.width * 0.5, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + from.width * 0.5, from.y + from.height / 2 + 8, { steps: 3 })
  const y = where === 'above' ? to.y + 3 : to.y + to.height - 3
  await page.mouse.move(to.x + to.width * 0.5, y, { steps: 10 })
  await expect(page.locator('[data-drop]')).toHaveCount(1)
  await page.mouse.up()
  await expect(page.locator('[data-drop]')).toHaveCount(0)
}

test('Classic map navigation without a focus click, overlay layout and explorer ordering', async () => {
  test.setTimeout(240000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-explorer-'))
  const workspace = join(directory, '中文 排序项目')
  await mkdir(workspace)
  const image = join(directory, '原始影像.tif')
  execFileSync(
    resolve(
      process.platform === 'win32'
        ? '../../backend/.venv/Scripts/python.exe'
        : '../../backend/.venv/bin/python',
    ),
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
      expect(response.ok, await response.clone().text()).toBe(true)
      return response.json()
    }
    const sensors = await rest('/api/v1/sensors')
    const wheat = await rest('/api/v1/experiments', 'POST', { code: 'YC01', name: '盐城小麦试验' })
    const maize = await rest('/api/v1/experiments', 'POST', { code: 'DZ01', name: '邓州玉米试验' })
    const observe = (experiment: { id: string }, code: string, name: string, date: string) =>
      rest('/api/v1/observations', 'POST', {
        experiment_id: experiment.id,
        code,
        name,
        observed_at: `${date}T00:00:00Z`,
        sensor_profile_id: sensors[0].id,
      })
    // Created out of date order: the explorer still lists observations by date by default.
    const second = await observe(wheat, 'R02', '返青期', '2026-04-02')
    const first = await observe(wheat, 'R01', '越冬期', '2026-03-20')
    const third = await observe(wheat, 'R03', '拔节期', '2026-05-10')
    const corn = await observe(maize, 'R01', '苗期', '2026-06-27')
    await app.evaluate(({ dialog }, value) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [value] })
    }, image)
    await page.evaluate(() => window.yzpt.dialogs.open('raster'))
    const job = await rest('/api/v1/datasets:import', 'POST', {
      path: image,
      observation_id: first.id,
      kind: 'raster',
    })
    await expect
      .poll(
        async () =>
          (await rest('/api/v1/jobs')).find((item: { id: string }) => item.id === job.id)?.state,
        { timeout: 60000 },
      )
      .toBe('succeeded')
    const field = await rest('/api/v1/fields', 'POST', {
      observation_id: first.id,
      code: 'F01',
      name: '田块',
      crs: 'EPSG:32650',
    })
    const ring = [
      [500008, 3299958],
      [500043, 3299958],
      [500043, 3299992],
      [500008, 3299992],
      [500008, 3299958],
    ]
    await rest('/api/v1/plots:batch', 'POST', {
      type: 'FeatureCollection',
      observation_id: first.id,
      field_id: field.id,
      crs: 'EPSG:32650',
      revision: 0,
      features: [
        { type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: {} },
      ],
    })
    const [raster] = await rest(`/api/v1/datasets?observation_id=${first.id}`)

    await page.reload()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const store = <T>(key: 'mapView' | 'observationId') =>
      page.evaluate(async (name) => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        return JSON.parse(JSON.stringify(useWorkbench()[name] ?? null))
      }, key) as Promise<T>
    const experimentRows = page.locator('.explorer .experiment-row')
    const observationRow = (name: string) =>
      page.locator('.explorer .observation-row', { hasText: name })
    const labels = (locator: Locator) => locator.locator('.tree-label').allTextContents()
    await expect(experimentRows.locator('.tree-label')).toHaveText(['盐城小麦试验', '邓州玉米试验'])
    await expect(
      page.locator('.explorer .experiment-node').first().locator('.observation-row .tree-label'),
    ).toHaveText(['越冬期', '返青期', '拔节期'])
    await expect(experimentRows.first()).toContainText('YC01')

    // ---- 1/2: wheel and drag act immediately, without a focus click ----
    await observationRow('越冬期').click()
    const canvas = page.locator('.map-canvas')
    await expect(canvas).toBeVisible()
    await expect(canvas).toHaveAttribute('aria-busy', 'false')
    await expect
      .poll(async () => (await store<{ resolution?: number }>('mapView')).resolution ?? 1e9, {
        timeout: 15000,
      })
      .toBeLessThan(1)
    const box = (await canvas.boundingBox())!
    const probe = async (label: string) => {
      // The pointer arrives from outside the map; nothing inside the map is clicked first.
      await page.mouse.move(box.x - 40, box.y + 40)
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 })
      const before = await store<{ resolution: number; center: number[] }>('mapView')
      await page.mouse.wheel(0, -400)
      await expect
        .poll(async () => (await store<{ resolution: number }>('mapView')).resolution, {
          message: `${label}: wheel zoom`,
        })
        .toBeLessThan(before.resolution * 0.8)
      const zoomed = await store<{ center: number[] }>('mapView')
      await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.4)
      await page.mouse.down()
      await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.6, { steps: 10 })
      await page.mouse.up()
      await expect
        .poll(async () => JSON.stringify((await store<{ center: number[] }>('mapView')).center), {
          message: `${label}: first drag pans`,
        })
        .not.toBe(JSON.stringify(zoomed.center))
    }
    await probe('opened from explorer')
    await page.getByRole('tab', { name: '概览', exact: true }).click()
    await page.getByRole('tab', { name: '地图', exact: true }).click()
    await expect(canvas).toBeVisible()
    await probe('overview tab back to map')
    await observationRow('苗期').click()
    await observationRow('越冬期').click()
    await expect(page.locator('.explorer .observation-row.active')).toContainText('越冬期')
    await page.waitForTimeout(400)
    await probe('switched observations')

    // ---- 3: the save prompt stacks under the basemap picker ----
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const workbench = useWorkbench()
      workbench.edited({ ...workbench.collection })
    })
    const save = page.locator('.map-save')
    const basemap = page.locator('.map-basemap')
    await expect(save).toBeVisible()
    const [saveBox, basemapBox] = [(await save.boundingBox())!, (await basemap.boundingBox())!]
    expect(saveBox.y).toBeGreaterThanOrEqual(basemapBox.y + basemapBox.height)
    expect(Math.abs(saveBox.x + saveBox.width - (basemapBox.x + basemapBox.width))).toBeLessThan(2)
    await page.getByRole('combobox', { name: '数字底图', exact: true }).click()
    await expect(page.getByRole('option', { name: '高德地图', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await page.screenshot({ path: '../../artifacts/classic-map-save-basemap.png' })
    await save.getByRole('button', { name: /保存/ }).click()
    await expect(save).toHaveCount(0)

    // ---- 4: layers, including the digital plot layer ----
    const layerRows = page.locator('.explorer .layers-section [data-sort-group="layers"]')
    const plotRow = page.locator('.explorer .plot-layer-row')
    const rasterRow = page.locator('.explorer .layer-row', { hasText: '原始影像' })
    await expect(layerRows).toHaveCount(2)
    await expect(layerRows.first()).toHaveClass(/plot-layer-row/)
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      useWorkbench().mapAction('extent')
    })
    const browserWindow = await app.browserWindow(page)
    /** Yellow plot outline pixels actually composited in the map viewport. */
    const plotPixels = async () => {
      await page.waitForTimeout(700)
      await expect(canvas).toHaveAttribute('aria-busy', 'false')
      const rect = (await canvas.boundingBox())!
      return browserWindow.evaluate(async (browser, area) => {
        const bitmap = (
          await browser.webContents.capturePage({
            x: Math.round(area.x + 60),
            y: Math.round(area.y + 60),
            width: Math.round(area.width - 120),
            height: Math.round(area.height - 160),
          })
        ).toBitmap()
        let count = 0
        for (let index = 0; index < bitmap.length; index += 4)
          if (bitmap[index + 2] > 200 && bitmap[index + 1] > 140 && bitmap[index] < 80) count++
        return count
      }, rect)
    }
    expect(await plotPixels()).toBeGreaterThan(50)
    const selectedBefore = await store<string>('observationId')
    await drag(page, plotRow, rasterRow, 'below')
    await expect(layerRows.last()).toHaveClass(/plot-layer-row/)
    expect(await store<string>('observationId')).toBe(selectedBefore)
    await expect
      .poll(async () =>
        (await rest(`/api/v1/observations/${first.id}/layers`)).map(
          (item: { id: string }) => item.id,
        ),
      )
      .toEqual([raster.id, 'plots'])
    // Below the opaque image the outlines are no longer drawn.
    expect(await plotPixels()).toBe(0)
    await plotRow.click({ button: 'right' })
    const menu = page.getByRole('menu')
    await expect(menu.getByRole('menuitem', { name: '移至底部' })).toBeDisabled()
    await menu.getByRole('menuitem', { name: '移至顶部' }).click()
    await expect(layerRows.first()).toHaveClass(/plot-layer-row/)
    expect(await plotPixels()).toBeGreaterThan(50)
    await plotRow.focus()
    await page.keyboard.press('Alt+ArrowDown')
    await expect(layerRows.last()).toHaveClass(/plot-layer-row/)
    await expect(plotRow).toBeFocused()
    await expect
      .poll(async () =>
        (await rest(`/api/v1/observations/${first.id}/layers`)).map(
          (item: { id: string }) => item.id,
        ),
      )
      .toEqual([raster.id, 'plots'])

    // ---- 4: experiments and observations ----
    await drag(page, experimentRows.nth(1), experimentRows.first(), 'above')
    await expect(experimentRows.locator('.tree-label')).toHaveText(['邓州玉米试验', '盐城小麦试验'])
    expect(await store<string>('observationId')).toBe(first.id)
    await expect
      .poll(async () => (await rest('/api/v1/experiments')).map((item: { id: string }) => item.id))
      .toEqual([maize.id, wheat.id])
    const wheatObservations = page
      .locator('.explorer .experiment-node', { hasText: '盐城小麦试验' })
      .locator('.observation-row')
    await observationRow('拔节期').click({ button: 'right' })
    await expect(menu.getByRole('menuitem', { name: '按日期排序' })).toBeDisabled()
    await menu.getByRole('menuitem', { name: '移至顶部' }).click()
    await expect(wheatObservations.locator('.tree-label')).toHaveText([
      '拔节期',
      '越冬期',
      '返青期',
    ])
    await drag(page, observationRow('越冬期'), observationRow('返青期'), 'below')
    await expect(wheatObservations.locator('.tree-label')).toHaveText([
      '拔节期',
      '返青期',
      '越冬期',
    ])
    expect(await store<string>('observationId')).toBe(first.id)
    await expect
      .poll(async () =>
        (await rest(`/api/v1/observations?experiment_id=${wheat.id}`)).map(
          (item: { id: string }) => item.id,
        ),
      )
      .toEqual([third.id, second.id, first.id])
    await observationRow('返青期').focus()
    await page.keyboard.press('Alt+ArrowUp')
    await expect(wheatObservations.locator('.tree-label')).toHaveText([
      '返青期',
      '拔节期',
      '越冬期',
    ])
    await page.screenshot({ path: '../../artifacts/classic-explorer.png' })

    // Everything survives a reload; date order can be restored.
    await page.reload()
    await expect(page.locator('.explorer')).toBeVisible()
    await expect(experimentRows.locator('.tree-label')).toHaveText(['邓州玉米试验', '盐城小麦试验'])
    await expect(wheatObservations.locator('.tree-label')).toHaveText([
      '返青期',
      '拔节期',
      '越冬期',
    ])
    await expect(layerRows.last()).toHaveClass(/plot-layer-row/)
    expect(await labels(wheatObservations)).toEqual(['返青期', '拔节期', '越冬期'])
    await observationRow('拔节期').click({ button: 'right' })
    await menu.getByRole('menuitem', { name: '按日期排序' }).click()
    await expect(wheatObservations.locator('.tree-label')).toHaveText([
      '越冬期',
      '返青期',
      '拔节期',
    ])
    await experimentRows.first().click({ button: 'right' })
    await expect(menu.getByRole('menuitem', { name: '移至顶部' })).toBeDisabled()
    await menu.getByRole('menuitem', { name: '下移' }).click()
    await expect(experimentRows.locator('.tree-label')).toHaveText(['盐城小麦试验', '邓州玉米试验'])
    expect(corn.id).toBeTruthy()
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
