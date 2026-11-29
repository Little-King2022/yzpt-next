import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

test('private real imagery: map performance, rotated rectangle, scope switching', async () => {
  test.setTimeout(180000)
  const runId = new Date().toISOString().replace(/[:.]/g, '-')
  const reportFile = resolve('../../artifacts/real-acceptance/report.json')
  let report: {
    workspace: string
    observation_id: string
    inputs: { model: string }
    imports: { name: string; dataset_id: string }[]
  }
  try {
    report = JSON.parse(await readFile(reportFile, 'utf8'))
  } catch {
    test.skip(true, 'Run resources/tools/accept_real.py with authorized private inputs first')
    return
  }
  const directory = resolve(`../../artifacts/real-acceptance/desktop-settings-${Date.now()}`)
  await mkdir(directory, { recursive: true })
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: directory,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const state = () =>
    page.evaluate(async () => {
      // Read actual Pinia state from Vite's development module; no API or data mocks.
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const store = useWorkbench()
      return {
        observation: store.observationId,
        experiment: store.experimentId,
        dataset: store.datasetId,
        features: JSON.parse(JSON.stringify(store.collection.features)),
        layers: store.datasets.length,
        dirty: store.dirty,
        pending: store.pending?.features.length || 0,
        mapView: JSON.parse(JSON.stringify(store.mapView)),
        visible: Object.fromEntries(
          store.datasets.map((item: any) => [item.name, item.data.style?.visible !== false]),
        ),
      }
    })
  try {
    await expect(page.locator('.launcher-tile').nth(1)).toBeVisible()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, report.workspace)
    await page.locator('.launcher-tile').nth(1).click()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.observation-row').filter({ hasText: '真实航拍' })).toBeVisible()
    const draftDialog = page.getByRole('dialog', { name: '草稿', exact: true })
    // Reopening restores the last observation, which may offer an earlier unsaved draft.
    await page.waitForTimeout(1500)
    if (await draftDialog.isVisible())
      await draftDialog.getByRole('button', { name: '放弃', exact: true }).click()
    await page.locator('.observation-row').filter({ hasText: '真实航拍' }).click()
    await expect
      .poll(async () => (await draftDialog.isVisible()) || (await state()).layers === 2)
      .toBe(true)
    if (await draftDialog.isVisible())
      await draftDialog.getByRole('button', { name: '放弃', exact: true }).click()
    await expect.poll(async () => (await state()).layers).toBe(2)
    const setVisible = async (name: string, visible: boolean) => {
      if ((await state()).visible[name] !== visible)
        await page.locator('.layer-row').filter({ hasText: name }).locator('.layer-eye').click()
      await expect.poll(async () => (await state()).visible[name]).toBe(visible)
    }
    await setVisible('wyl0716rbg', false)
    await setVisible('20220307_DGB_RG_30', false)
    await page.locator('.layer-name').filter({ hasText: '20220307_DGB_RG_30' }).click()
    await page.waitForTimeout(500)
    await page.reload()
    await expect.poll(async () => (await state()).layers).toBe(2)
    const cdp = await page.context().newCDPSession(page)
    const gb = report.imports.find((row) => row.name === '20220307_DGB_RG_30')!
    const cameraAtStart = (await state()).mapView
    const canvasAtStart = await page.locator('.map-canvas').boundingBox()
    const clock = await page.evaluate(() => {
      const capture: {
        marks: number[]
        inputs: { type: string; at: number; target: string }[]
        busy: { at: number; value: string | null }[]
        resources: object[]
      } = { marks: [], inputs: [], busy: [], resources: [] }
      ;(window as any).__realPerf = capture
      const relevant = (name: string) => /\/api\/v1\/(tiles|datasets|agent\/snapshot)/.test(name)
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (entry.name === 'yzpt:map-ready') capture.marks.push(entry.startTime)
          else if (entry.entryType === 'resource' && relevant(entry.name))
            capture.resources.push(entry.toJSON())
        }
      })
      observer.observe({ entryTypes: ['mark', 'resource'] })
      capture.resources.push(
        ...performance
          .getEntriesByType('resource')
          .filter((entry) => relevant(entry.name))
          .map((entry) => entry.toJSON()),
      )
      for (const type of ['pointerdown', 'click'])
        document.addEventListener(
          type,
          (event) => {
            const target = event.target as HTMLElement
            if (target.closest('.layer-eye'))
              capture.inputs.push({
                type,
                at: performance.now(),
                target: target.closest('.layer-row')?.textContent?.trim().slice(0, 100) || '',
              })
          },
          true,
        )
      const canvas = document.querySelector('.map-canvas')!
      new MutationObserver(() =>
        capture.busy.push({ at: performance.now(), value: canvas.getAttribute('aria-busy') }),
      ).observe(canvas, { attributes: true, attributeFilter: ['aria-busy'] })
      return { time_origin: performance.timeOrigin, dpr: devicePixelRatio }
    })
    const networkTimeline: {
      kind: string
      url: string
      request_id: string
      at: number
      status?: number
    }[] = []
    const networkRequests = new Map<string, { url: string; offset: number }>()
    cdp.on('Network.requestWillBeSent', (event) => {
      if (!(
        event.request.url.includes(`/tiles/${gb.dataset_id}/`) ||
        /\/api\/v1\/(datasets|agent\/snapshot)/.test(event.request.url)
      ))
        return
      const offset = event.wallTime * 1000 - event.timestamp * 1000 - clock.time_origin
      networkRequests.set(event.requestId, { url: event.request.url, offset })
      networkTimeline.push({
        kind: 'request',
        url: event.request.url,
        request_id: event.requestId,
        at: event.timestamp * 1000 + offset,
      })
    })
    cdp.on('Network.responseReceived', (event) => {
      const request = networkRequests.get(event.requestId)
      if (request)
        networkTimeline.push({
          kind: 'response',
          url: request.url,
          request_id: event.requestId,
          at: event.timestamp * 1000 + request.offset,
          status: event.response.status,
        })
    })
    cdp.on('Network.loadingFinished', (event) => {
      const request = networkRequests.get(event.requestId)
      if (request)
        networkTimeline.push({
          kind: 'finished',
          url: request.url,
          request_id: event.requestId,
          at: event.timestamp * 1000 + request.offset,
        })
    })
    await cdp.send('Network.enable')
    await cdp.send('Network.clearBrowserCache')
    await cdp.send('Network.setCacheDisabled', { cacheDisabled: true })
    let firstTile = 0
    const started = performance.now()
    const browserStarted = await page.evaluate(() => performance.now())
    page.on('response', (response) => {
      if (
        !firstTile &&
        response.url().includes(`/tiles/${gb.dataset_id}/`) &&
        response.status() === 200
      )
        firstTile = performance.now() - started
    })
    await setVisible('20220307_DGB_RG_30', true)
    await expect.poll(() => firstTile).toBeGreaterThan(0)
    const ready = () =>
      page.evaluate(
        (start) =>
          performance
            .getEntriesByName('yzpt:map-ready')
            .filter((entry) => entry.startTime > start)
            .at(-1)?.startTime || 0,
        browserStarted,
      )
    await expect.poll(ready).toBeGreaterThan(browserStarted)
    await expect(page.locator('.map-canvas')).toHaveAttribute('aria-busy', 'false')
    const viewportMs = (await ready()) - browserStarted
    // Allow the complete viewport to settle before measuring interactive frames.
    await page.waitForTimeout(1000)
    const browserPerformance = await page.evaluate(() => ({
      ...(window as any).__realPerf,
      captured_at: performance.now(),
    }))
    await writeFile(
      resolve('../../artifacts/real-acceptance/desktop-render-diagnostics.json'),
      JSON.stringify(
        {
          run_id: runId,
          browser_started: browserStarted,
          viewport_ms: viewportMs,
          threshold_ms: 1500,
          camera_at_start: cameraAtStart,
          canvas_at_start: canvasAtStart,
          clock,
          browser: browserPerformance,
          network: networkTimeline,
        },
        null,
        2,
      ),
    )
    await cdp.send('Performance.enable')
    const before = await cdp.send('Performance.getMetrics')
    const canvas = page.locator('.map-canvas')
    const bounds = (await canvas.boundingBox())!
    await page.evaluate(() => {
      const frameTimes: number[] = []
      let last = performance.now()
      ;(window as any).__frames = frameTimes
      ;(window as any).__panning = true
      const tick = () => {
        if (!(window as any).__panning) return
        const now = performance.now()
        frameTimes.push(now - last)
        last = now
        requestAnimationFrame(tick)
      }
      requestAnimationFrame(tick)
    })
    await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)
    await page.mouse.down()
    await page.mouse.move(bounds.x + bounds.width / 2 + 130, bounds.y + bounds.height / 2 + 60, {
      steps: 90,
    })
    await page.mouse.up()
    await page.evaluate(() => {
      ;(window as any).__panning = false
    })
    await page.waitForTimeout(3200)
    const frames = await page.evaluate(() => (window as any).__frames as number[])
    const after = await cdp.send('Performance.getMetrics')
    const memoryBefore = await app.evaluate(({ app }) =>
      app
        .getAppMetrics()
        .filter((item) => ['Browser', 'Tab'].includes(item.type))
        .map((item) => ({ type: item.type, working_set_kb: item.memory.workingSetSize })),
    )
    const original = (await state()).features.length
    const originalIds = new Set((await state()).features.map((feature: any) => feature.id))
    const ribbonButton = (name: string) =>
      page.locator('.ribbon-body').getByRole('button', { name, exact: true }).first()
    await page.getByRole('tab', { name: '数字小区', exact: true }).click()
    await ribbonButton('旋转矩形').click()
    const click = async (x: number, y: number) => {
      await page.mouse.click(bounds.x + x, bounds.y + y)
      await page.waitForTimeout(280)
    }
    await click(bounds.width * 0.3, bounds.height * 0.32)
    await click(bounds.width * 0.48, bounds.height * 0.43)
    await page.mouse.move(bounds.x + bounds.width * 0.42, bounds.y + bounds.height * 0.6, {
      steps: 10,
    })
    await page.waitForTimeout(180)
    await expect(page.locator('.map-pill.accent')).toContainText('宽度')
    await page.screenshot({ path: '../../artifacts/real-acceptance/rotated-preview.png' })
    await click(bounds.width * 0.42, bounds.height * 0.6)
    await expect.poll(async () => (await state()).features.length).toBe(original + 1)
    const ring = (await state()).features.find((feature: any) => !originalIds.has(feature.id))
      .geometry.coordinates[0]
    expect(ring).toHaveLength(5)
    expect(ring[0]).toEqual(ring[4])
    expect(Math.abs(ring[1][0] - ring[0][0])).toBeGreaterThan(0)
    expect(Math.abs(ring[1][1] - ring[0][1])).toBeGreaterThan(0)
    await page.keyboard.press('ControlOrMeta+z')
    await expect.poll(async () => (await state()).features.length).toBe(original)
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+Shift+z' : 'Control+y')
    await expect.poll(async () => (await state()).features.length).toBe(original + 1)
    await page.keyboard.press('Escape')
    await ribbonButton('选择').click()
    const pixelOf = async (point: number[]) => {
      const view = (await state()).mapView
      const x = (point[0] * Math.PI * 6378137) / 180
      const y = Math.log(Math.tan(Math.PI / 4 + (point[1] * Math.PI) / 360)) * 6378137
      return [
        bounds.x + bounds.width / 2 + (x - view.center[0]) / view.resolution,
        bounds.y + bounds.height / 2 - (y - view.center[1]) / view.resolution,
      ]
    }
    await expect(page.locator('.statusbar')).toContainText('已选 1')
    await ribbonButton('捕捉').click()
    await ribbonButton('修改顶点').click()
    const vertex = await pixelOf(ring[0])
    await page.mouse.move(vertex[0], vertex[1])
    await page.mouse.down()
    await page.mouse.move(vertex[0] - 18, vertex[1] + 8, { steps: 12 })
    await page.mouse.up()
    await expect
      .poll(async () =>
        JSON.stringify(
          (await state()).features.find((feature: any) => !originalIds.has(feature.id)).geometry
            .coordinates,
        ),
      )
      .not.toBe(JSON.stringify([ring]))
    await ribbonButton('选择').click()
    const saved = page.waitForResponse(
      (response) => response.url().includes('/plots:batch') && response.status() === 200,
    )
    await page.keyboard.press('ControlOrMeta+s')
    const confirm = page.getByRole('alertdialog')
    await expect.poll(async () => (await confirm.isVisible()) || !(await state()).dirty).toBe(true)
    if (await confirm.isVisible())
      await confirm.getByRole('button', { name: '保存', exact: true }).click()
    const persisted = await (await saved).json()
    await expect.poll(async () => (await state()).dirty).toBe(false)
    await page.reload()
    await expect.poll(async () => (await state()).features.length).toBe(original + 1)
    // Historical terminal Job events must not recreate a discarded candidate review.
    await page.waitForTimeout(750)
    expect((await state()).pending).toBe(0)
    expect((await state()).features).toEqual(persisted.features)
    await page.screenshot({ path: '../../artifacts/real-acceptance/desktop-real.png' })
    await page.locator('.experiment-row').first().click()
    await expect.poll(async () => (await state()).observation).toBe('')
    expect((await state()).layers).toBe(0)
    expect((await state()).features).toHaveLength(0)
    await page.locator('.observation-row').filter({ hasText: '真实航拍' }).click()
    await expect.poll(async () => (await state()).features.length).toBe(original + 1)
    await setVisible('wyl0716rbg', true)
    await setVisible('20220307_DGB_RG_30', false)
    await page.locator('.layer-name').filter({ hasText: 'wyl0716rbg' }).click()
    await page.getByRole('tab', { name: '数字小区', exact: true }).click()
    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, report.inputs.model)
    await ribbonButton('自动标注').click()
    const modelDialog = page.getByRole('dialog')
    // The self-trained plot model ships with the app (resources/models, Git LFS).
    const card = modelDialog.locator('.model-card')
    await expect(card).toContainText('yolo11x-seg · 960×960 · plot')
    await expect(card).toContainText('随附')
    await expect(card).toContainText('efa16878195624a5')
    // Adding the same weights again reuses the bundled add-in instead of copying them.
    await modelDialog.getByRole('button', { name: /添加模型/ }).click()
    await expect(card).toContainText('随附')
    await expect(modelDialog.getByRole('button', { name: '删除', exact: true })).toHaveCount(0)
    await expect(modelDialog.getByRole('spinbutton', { name: '置信度' })).toHaveValue('0.45')
    await page.screenshot({ path: '../../artifacts/real-acceptance/auto-model.png' })
    await modelDialog.getByRole('button', { name: '运行', exact: true }).click()
    await expect(page.locator('.map-pill.warning')).toContainText('28', { timeout: 120000 })
    await expect(page.locator('.inspector-panel .histogram')).toBeVisible()
    await page.waitForTimeout(1200)
    await page.screenshot({ path: '../../artifacts/real-acceptance/auto-review.png' })
    await page
      .locator('.inspector-section.actions')
      .getByRole('button', { name: '放弃', exact: true })
      .click()
    await expect(page.locator('.map-pill.warning')).not.toBeVisible()
    const memoryAfter = await app.evaluate(({ app }) =>
      app
        .getAppMetrics()
        .filter((item) => ['Browser', 'Tab'].includes(item.type))
        .map((item) => ({ type: item.type, working_set_kb: item.memory.workingSetSize })),
    )
    const credentials = await page.evaluate(() => window.yzpt.backend())
    const backendPort = Number(new URL(credentials.baseUrl).port)
    const backendMemory = JSON.parse(
      execFileSync(
        'powershell.exe',
        [
          '-NoProfile',
          '-Command',
          `Get-Process -Id (Get-NetTCPConnection -LocalPort ${backendPort} -State Listen).OwningProcess | Select-Object WorkingSet64,PrivateMemorySize64 | ConvertTo-Json -Compress`,
        ],
        { encoding: 'utf8', windowsHide: true },
      ),
    )
    const idleMb =
      memoryAfter.reduce((sum, item) => sum + item.working_set_kb / 1024, 0) +
      backendMemory.WorkingSet64 / 1048576
    // Idle memory is recorded, not asserted (D-42): no memory limit during development.
    console.log(
      `idle memory ${idleMb.toFixed(1)} MiB`,
      JSON.stringify({
        electron: memoryAfter.map((item) => [item.type, Math.round(item.working_set_kb / 1024)]),
        backend: Math.round(backendMemory.WorkingSet64 / 1048576),
      }),
    )
    await writeFile(
      resolve('../../artifacts/real-acceptance/process-memory.json'),
      JSON.stringify(
        {
          run_id: runId,
          before: memoryBefore,
          after: memoryAfter,
          backend: backendMemory,
          total_idle_mb:
            memoryAfter.reduce((sum, item) => sum + item.working_set_kb / 1024, 0) +
            backendMemory.WorkingSet64 / 1048576,
          scope:
            'Electron Browser + Tab working sets + backend working set; excludes GPU/utility/active algorithm worker',
        },
        null,
        2,
      ),
    )
    await writeFile(
      resolve('../../artifacts/real-acceptance/desktop-metrics.json'),
      JSON.stringify(
        {
          run_id: runId,
          measured_at: new Date().toISOString(),
          first_tile_ms: firstTile,
          viewport_ms: viewportMs,
          vertex_modified: true,
          frame_count: frames.length,
          frame_mean_ms: frames.reduce((a, b) => a + b, 0) / frames.length,
          fps: 1000 / (frames.reduce((a, b) => a + b, 0) / frames.length),
          before: before.metrics,
          after: after.metrics,
          rotated_rectangle: true,
          undo_redo: true,
          save_reload_exact: true,
          scope_isolation: true,
          errors,
        },
        null,
        2,
      ),
    )
    expect(viewportMs).toBeLessThanOrEqual(1500)
    expect(1000 / (frames.reduce((a, b) => a + b, 0) / frames.length)).toBeGreaterThanOrEqual(30)
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
