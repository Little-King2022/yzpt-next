import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

test('Classic compass, V rotation, swipe rendering and view recovery', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-map-'))
  const workspace = join(directory, '中文 地图项目')
  await mkdir(workspace)
  const images = [join(directory, '原始影像.tif'), join(directory, '对照影像.tif')]
  images.forEach((path, index) =>
    execFileSync(
      resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
      [resolve('../../backend/tests/create_fixture.py'), path, ...(index ? ['--invert'] : [])],
      { env: { ...process.env, PYTHONUTF8: '1' } },
    ),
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
      expect(response.ok).toBe(true)
      return response.json()
    }
    const experiment = await rest('/api/v1/experiments', 'POST', { code: 'T01', name: '地图实验' })
    const sensors = await rest('/api/v1/sensors')
    const observation = await rest('/api/v1/observations', 'POST', {
      experiment_id: experiment.id,
      code: 'R01',
      name: '地图观测',
      observed_at: '2026-11-17T00:00:00Z',
      sensor_profile_id: sensors[0].id,
    })
    for (const path of images) {
      await app.evaluate(({ dialog }, value) => {
        dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [value] })
      }, path)
      await page.evaluate(() => window.yzpt.dialogs.open('raster'))
      const job = await rest('/api/v1/datasets:import', 'POST', {
        path,
        observation_id: observation.id,
        kind: 'raster',
      })
      await expect
        .poll(
          async () =>
            (await rest('/api/v1/jobs')).find((item: { id: string }) => item.id === job.id)?.state,
          { timeout: 60000 },
        )
        .toBe('succeeded')
    }
    await page.reload()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    await page.evaluate(async (id) => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      await useWorkbench().openObservation(id)
    }, observation.id)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    const canvas = page.locator('.map-canvas')
    await expect(canvas).toBeVisible()
    await expect(page.locator('.map-compass')).toContainText('0.0°')
    await expect(canvas).toHaveAttribute('aria-busy', 'false')
    const box = (await canvas.boundingBox())!
    const state = () =>
      page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        const store = useWorkbench()
        return JSON.parse(
          JSON.stringify({
            camera: store.mapView,
            collection: store.collection,
            dirty: store.dirty,
            selected: store.selectedIds,
            tool: store.tool,
          }),
        )
      })
    // The observation's initial fit animates, then persists; interact only with the fitted view.
    await expect.poll(async () => (await state()).camera.resolution ?? Infinity, { timeout: 15000 }).toBeLessThan(1)
    const rotate = async () => {
      await canvas.focus()
      await page.keyboard.down('v')
      await page.mouse.move(box.x + box.width * 0.75, box.y + box.height * 0.5)
      await page.mouse.down()
      await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.75, { steps: 12 })
      await page.mouse.up()
      await page.keyboard.up('v')
    }
    const tool = (id: string) =>
      page.evaluate(async (command) => {
        const { useCommands } = await import('/src/app/commands.ts' as string)
        await useCommands().execute(command)
      }, id)
    const click = (x: number, y: number, right = false) =>
      page.mouse.click(box.x + box.width * x, box.y + box.height * y, {
        button: right ? 'right' : 'left',
      })
    // Right-click finishes using only committed vertices and never opens the context menu.
    await tool('map.distance')
    await click(0.35, 0.4)
    await click(0.55, 0.4)
    await click(0.7, 0.7, true)
    await expect(page.locator('.map-pill .mono')).toHaveText(/^\d+\.\d{2} m$/)
    await expect(page.locator('.context-menu')).toHaveCount(0)
    const distance = await page.locator('.map-pill .mono').textContent()
    await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.8)
    await expect(page.locator('.map-pill .mono')).toHaveText(distance!)
    // An incomplete sketch is cancelled, rather than yielding a zero/invalid measurement.
    await click(0.35, 0.4)
    await click(0.7, 0.7, true)
    await expect(page.locator('.map-pill .mono')).toHaveCount(0)
    await tool('map.area')
    await click(0.35, 0.4)
    await click(0.55, 0.4)
    await click(0.55, 0.6)
    await click(0.7, 0.7, true)
    await expect(page.locator('.map-pill .mono')).toHaveText(/^\d+\.\d{2} m²$/)
    await expect(page.locator('.context-menu')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await click(0.2, 0.8, true)
    await expect(page.getByRole('menuitem', { name: '复制坐标', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    // A temporary rotation cannot create a polygon, change selection, or dirty the draft.
    await page.evaluate(async () => {
      const { useCommands } = await import('/src/app/commands.ts' as string)
      await useCommands().execute('plot.draw')
    })
    const before = await state()
    await rotate()
    await expect
      .poll(async () => Math.abs((await state()).camera.rotation || 0))
      .toBeGreaterThan(0.5)
    const after = await state()
    expect(after.collection).toEqual(before.collection)
    expect(after.dirty).toBe(before.dirty)
    expect(after.selected).toEqual(before.selected)
    expect(after.tool).toBe('draw')
    await page.locator('.map-compass').click()
    await expect.poll(async () => (await state()).camera.rotation).toBe(0)
    await page.evaluate(async () => {
      const { useCommands } = await import('/src/app/commands.ts' as string)
      await useCommands().execute('map.previous')
    })
    await expect
      .poll(async () => Math.abs((await state()).camera.rotation || 0))
      .toBeGreaterThan(0.5)
    const savedRotation = (await state()).camera.rotation
    await page.reload()
    await expect(canvas).toBeVisible()
    await expect.poll(async () => (await state()).camera.rotation).toBeCloseTo(savedRotation, 6)
    await expect(page.locator('.map-compass > span')).not.toHaveText('0.0°')
    await page.locator('.map-compass').click()
    await expect.poll(async () => (await state()).camera.rotation).toBe(0)
    // Hide one source in the saved style: comparison may reveal it temporarily.
    const datasets = await rest(`/api/v1/datasets?observation_id=${observation.id}`)
    await page.evaluate(async (id) => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const store = useWorkbench()
      const record = store.datasets.find((item: { id: string }) => item.id === id)!
      await store.updateDataset(record, { style: { ...record.data.style, visible: false } })
    }, datasets[0].id)
    const stylesBefore = (await rest(`/api/v1/datasets?observation_id=${observation.id}`)).map(
      (item: { id: string; data: { style: unknown } }) => ({ id: item.id, style: item.data.style }),
    )
    await page
      .locator('.map-controls')
      .getByRole('button', { name: '卷帘对比', exact: true })
      .click()
    const slider = page.getByRole('slider', { name: '卷帘位置' })
    await expect(slider).toBeVisible()
    await expect(page.getByRole('combobox', { name: '卷帘图层', exact: true })).toBeVisible()
    await slider.focus()
    await page.keyboard.press('Home')
    await expect(slider).toHaveAttribute('aria-valuenow', '0')
    await expect(canvas).toHaveAttribute('aria-busy', 'false')
    await page.waitForTimeout(500)
    const sample = {
      x: box.x + box.width * 0.45,
      y: box.y + box.height * 0.6,
      width: 24,
      height: 24,
    }
    const backPixels = await page.screenshot({ clip: sample })
    await page.keyboard.press('End')
    await expect(slider).toHaveAttribute('aria-valuenow', '100')
    await page.waitForTimeout(250)
    const frontPixels = await page.screenshot({ clip: sample })
    expect(frontPixels.equals(backPixels)).toBe(false)
    // Pointer capture keeps the divider draggable, and the horizontal orientation renders too.
    await page.keyboard.press('Home')
    await page.mouse.move(box.x + 2, box.y + box.height * 0.55)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.55, { steps: 8 })
    await page.mouse.up()
    await expect
      .poll(async () => Number(await slider.getAttribute('aria-valuenow')))
      .toBeGreaterThan(55)
    await page.getByRole('combobox', { name: '卷帘方向', exact: true }).click()
    await page.getByRole('option', { name: '上下对比', exact: true }).click()
    await expect(slider).toHaveAttribute('aria-orientation', 'vertical')
    await page.getByRole('button', { name: '交换图层', exact: true }).click()
    await rotate()
    await page.screenshot({ path: '../../artifacts/classic-map-swipe.png' })
    await page.keyboard.press('Escape')
    await expect(slider).toHaveCount(0)
    expect(
      (await rest(`/api/v1/datasets?observation_id=${observation.id}`)).map(
        (item: { id: string; data: { style: unknown } }) => ({
          id: item.id,
          style: item.data.style,
        }),
      ),
    ).toEqual(stylesBefore)
    // Text entry and Ctrl+V must not engage map rotation.
    await page.locator('.map-compass').click()
    const nameInput = page
      .locator('.inspector-panel')
      .getByRole('textbox', { name: '名称', exact: true })
    const originalName = await nameInput.inputValue()
    await nameInput.focus()
    await page.keyboard.press('v')
    await expect(page.locator('.map-document')).not.toHaveClass(/rotating/)
    await nameInput.fill(originalName)
    await canvas.focus()
    await canvas.dispatchEvent('keydown', { key: 'v', code: 'KeyV', ctrlKey: true, bubbles: true })
    await expect(page.locator('.map-document')).not.toHaveClass(/rotating/)
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    const composer = page.getByRole('textbox', { name: '任务目标', exact: true })
    // With no configured model the composer is disabled; mode switching itself clears V.
    await expect(composer).toBeDisabled()
    await page.keyboard.press('v')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.map-document')).not.toHaveClass(/rotating/)
    // The rotate control is a toggle: the second click returns to selection and drags pan again.
    const rotateButton = page
      .locator('.map-controls')
      .getByRole('button', { name: '旋转地图', exact: true })
    await rotateButton.click()
    await expect(rotateButton).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('.map-document')).toHaveClass(/rotating/)
    await rotateButton.click()
    await expect(rotateButton).toHaveAttribute('aria-pressed', 'false')
    await expect(page.locator('.map-document')).not.toHaveClass(/rotating/)
    expect((await state()).tool).toBe('select')
    const panned = JSON.stringify((await state()).camera.center)
    await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.4)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.6, { steps: 10 })
    await page.mouse.up()
    await expect.poll(async () => JSON.stringify((await state()).camera.center)).not.toBe(panned)
    expect((await state()).camera.rotation || 0).toBe(0)
    // The same toggle applies to the Ribbon's measurement tools.
    await tool('map.distance')
    expect((await state()).tool).toBe('distance')
    await tool('map.distance')
    expect((await state()).tool).toBe('select')
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
