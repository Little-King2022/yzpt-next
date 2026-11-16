import { test, expect, _electron as electron, type Page } from '@playwright/test'
import { mkdtemp, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'
import { execFileSync } from 'node:child_process'

const shot = (page: Page, name: string) => page.screenshot({ path: `../../artifacts/${name}.png` })

test('start → project → experiment → observation with imagery → grid plots → edit → save → reopen', async () => {
  test.setTimeout(240000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-e2e-'))
  const workspace = join(directory, '中文 项目')
  await mkdir(workspace)
  const image = join(directory, '中文 测试影像.tif')
  execFileSync(
    resolve('../../backend/.venv/Scripts/python.exe'),
    [resolve('../../backend/tests/create_fixture.py'), image],
    { env: { ...process.env, PYTHONUTF8: '1' } },
  )
  const launch = () =>
    electron.launch({
      args: [resolve('.')],
      env: {
        ...Object.fromEntries(
          Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
        ),
        ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
        YZPT_USER_DATA: join(directory, 'app-settings'),
      },
    })
  let app = await launch()
  const page = await app.firstWindow()
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setSize(1600, 960))
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', async (response) => {
    if (response.status() >= 400 && response.url().includes('/api/'))
      console.log(response.status(), response.url(), await response.text())
  })
  const ribbonLabels = () =>
    page
      .locator('.ribbon-body .ribbon-button')
      .evaluateAll((items) => items.map((item) => item.textContent?.trim() || ''))
  const choose = (path: string) =>
    app.evaluate(({ dialog }, value) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [value] })
    }, path)
  try {
    // Start page instead of an empty workbench.
    await expect(page.locator('.start-page')).toBeVisible({ timeout: 30000 })
    await expect(page.locator('.ribbon')).toHaveCount(0)
    await shot(page, 'desktop-start')

    // New project: folder → name is derived → region code.
    await choose(workspace)
    await page.locator('.launcher-tile.primary').click()
    const modal = page.getByRole('dialog')
    await modal.getByRole('button', { name: '选择', exact: true }).click()
    await expect(modal.getByRole('textbox', { name: '名称', exact: true })).toHaveValue('中文 项目')
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('育种验证项目')
    await modal.getByRole('textbox', { name: '行政区划', exact: true }).fill('320682')
    await modal.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.agent-workspace')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Agent', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await expect(page.getByRole('textbox', { name: '任务目标', exact: true })).toBeDisabled()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.ribbon')).toBeVisible()
    await expect(page.locator('.overview h1')).toHaveText('育种验证项目')

    // Runtime cache settings persist across Backstage reopens.
    await page.locator('.file-tab').click()
    const backstage = page.getByRole('dialog', { name: '文件', exact: true })
    await backstage.getByRole('button', { name: '设置', exact: true }).click()
    await expect(backstage.locator('.memory-summary')).toContainText('GB')
    await backstage.getByRole('button', { name: '手动', exact: true }).click()
    const cacheInput = backstage.getByRole('spinbutton', { name: '处理缓存', exact: true })
    await expect(cacheInput).toBeEnabled()
    const cacheSaved = page.waitForResponse(
      (response) =>
        response.url().endsWith('/settings') &&
        response.request().method() === 'PUT' &&
        response.status() === 200,
    )
    await cacheInput.fill('512')
    await cacheInput.press('Tab')
    await cacheSaved
    await backstage.locator('.back-button').click()
    await page.locator('.file-tab').click()
    await backstage.getByRole('button', { name: '设置', exact: true }).click()
    await expect(cacheInput).toHaveValue('512')
    await shot(page, 'desktop-settings')
    await backstage.getByRole('button', { name: '自动', exact: true }).click()
    await expect(cacheInput).toHaveCount(0)
    await backstage.locator('.back-button').click()

    // Experiment from the overview empty state.
    await page.locator('.overview .empty-card').getByRole('button', { name: '新建实验' }).click()
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('验证实验')
    await modal.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.overview h1')).toHaveText('验证实验')
    await expect(page.locator('.explorer .experiment-row')).toContainText('T01')

    // Ribbon buttons always carry a label; split menus float above the documents.
    expect((await ribbonLabels()).every(Boolean)).toBe(true)
    await page.locator('.split-menu summary').first().click()
    const dropdown = page.locator('.split-menu[open] .ribbon-dropdown')
    await expect(dropdown).toBeVisible()
    await expect(dropdown).toContainText('导入点云')
    expect(
      await dropdown.evaluate((element) => {
        const rect = element.getBoundingClientRect()
        const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.bottom - 8)
        return (
          rect.bottom > element.closest('.ribbon')!.getBoundingClientRect().bottom &&
          !!hit &&
          element.contains(hit)
        )
      }),
    ).toBe(true)
    await shot(page, 'desktop-ribbon-menu')
    await page.keyboard.press('Escape')
    await expect(dropdown).toHaveCount(0)

    // Right-click menus on explorer rows.
    await page.locator('.explorer .experiment-row').click({ button: 'right' })
    const menu = page.locator('.context-menu')
    await expect(menu.getByRole('menuitem', { name: '新建观测' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)

    // Observation with imagery in a single step.
    await page.locator('.doc-actions').getByRole('button', { name: '新建观测' }).click()
    await expect(modal.getByRole('textbox', { name: '名称', exact: true })).not.toHaveValue('')
    await choose(image)
    await modal.getByRole('button', { name: /添加影像/ }).click()
    await expect(modal.locator('.file-item')).toContainText('中文 测试影像.tif')
    const tiles: number[] = []
    page.on('response', (response) => {
      if (response.url().includes('/tiles/')) tiles.push(response.status())
    })
    await modal.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.layer-row .layer-name', { hasText: '中文 测试影像' })).toBeVisible({
      timeout: 60000,
    })
    await expect.poll(() => tiles.filter((status) => status === 200).length).toBeGreaterThan(0)
    await expect(page.locator('.ribbon-tabs [role=tab][aria-selected=true]')).toHaveText('数字小区')
    await expect(page.locator('.ribbon-tabs .contextual')).toHaveText('影像')
    await page.waitForTimeout(800)
    await shot(page, 'desktop-imagery')

    // Grid plots: three clicks frame the trial block, the inspector sets rows × columns.
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '网格小区', exact: true })
      .click()
    await expect(page.locator('.steps li.current')).toContainText('起点')
    const box = (await page.locator('.map-canvas').boundingBox())!
    const at = (x: number, y: number) =>
      page.mouse.click(box.x + box.width * x, box.y + box.height * y)
    await at(0.35, 0.3)
    await at(0.65, 0.3)
    await expect(page.locator('.steps li.current')).toContainText('范围宽度')
    await at(0.6, 0.62)
    await expect(page.locator('.grid-result')).toBeVisible()
    await page.getByRole('spinbutton', { name: '行数', exact: true }).fill('3')
    await page.getByRole('spinbutton', { name: '行数', exact: true }).press('Enter')
    await page.getByRole('spinbutton', { name: '列数', exact: true }).fill('4')
    await page.getByRole('spinbutton', { name: '列数', exact: true }).press('Enter')
    await expect(page.locator('.grid-result')).toContainText('12')
    await shot(page, 'desktop-grid')
    await page.locator('.inspector-section.actions').getByRole('button', { name: '生成' }).click()
    await expect(page.locator('.map-save')).toBeVisible()
    await page.waitForTimeout(800)
    const beforeCandidate = await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const workbench = useWorkbench()
      const snapshot = {
        camera: JSON.parse(JSON.stringify(workbench.mapView)),
        collection: JSON.parse(JSON.stringify(workbench.collection)),
        selected: [...workbench.selectedIds],
        dirty: workbench.dirty,
        undo: workbench.canUndo,
        redo: workbench.canRedo,
      }
      // A controlled candidate arrival uses actual generated geometry, not model inference evidence.
      const pending = JSON.parse(JSON.stringify(workbench.collection))
      pending.features = pending.features.slice(0, 1)
      pending.features[0].id = 'candidate-' + pending.features[0].id
      workbench.pending = pending
      return JSON.stringify(snapshot)
    })
    await expect(page.locator('.map-pill.warning')).toContainText('1')
    await page.waitForTimeout(900)
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        const workbench = useWorkbench()
        return JSON.stringify({
          camera: JSON.parse(JSON.stringify(workbench.mapView)),
          collection: JSON.parse(JSON.stringify(workbench.collection)),
          selected: [...workbench.selectedIds],
          dirty: workbench.dirty,
          undo: workbench.canUndo,
          redo: workbench.canRedo,
        })
      }),
    ).toBe(beforeCandidate)
    await page
      .locator('.map-pill.warning')
      .getByRole('button', { name: '查看结果', exact: true })
      .click()
    await expect
      .poll(async () =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return JSON.stringify(useWorkbench().mapView)
        }),
      )
      .not.toBe(JSON.stringify(JSON.parse(beforeCandidate).camera))
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const workbench = useWorkbench()
      workbench.pending = null
      workbench.mapAction('previous')
    })
    await expect
      .poll(async () =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return JSON.stringify(useWorkbench().mapView)
        }),
      )
      .toBe(JSON.stringify(JSON.parse(beforeCandidate).camera))
    const beforeMode = await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const workbench = useWorkbench()
      document.querySelector('.map-canvas')!.setAttribute('data-preserved-map', 'yes')
      return JSON.stringify({
        collection: workbench.collection,
        selected: workbench.selectedIds,
        observation: workbench.observationId,
        dirty: workbench.dirty,
        undo: workbench.canUndo,
        redo: workbench.canRedo,
      })
    })
    await page.getByRole('button', { name: 'Agent', exact: true }).click()
    await expect(page.locator('.conversation')).toBeVisible()
    await expect(page.locator('.el-message-box')).toBeHidden()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.map-canvas')).toHaveAttribute('data-preserved-map', 'yes')
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        const workbench = useWorkbench()
        return JSON.stringify({
          collection: workbench.collection,
          selected: workbench.selectedIds,
          observation: workbench.observationId,
          dirty: workbench.dirty,
          undo: workbench.canUndo,
          redo: workbench.canRedo,
        })
      }),
    ).toBe(beforeMode)
    await page.keyboard.press('Control+s')
    await expect(page.getByText('已保存 12 个小区', { exact: true })).toBeVisible()
    await expect(page.locator('.map-save')).toHaveCount(0)

    // Leave the plot selection inspector before checking observation crop statistics.
    await at(0.05, 0.9)

    // M4: saved plots → crop manifest, resample → active raster, correction draft.
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '数据处理', exact: true }).click()
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '小区分割', exact: true })
      .click()
    const tool = page.locator('.tool-window')
    await expect(tool).toHaveAttribute('aria-label', '小区分割')
    await tool.getByRole('button', { name: '运行', exact: true }).click()
    await expect(tool).toHaveCount(0)
    await expect(page.getByText('小区分割完成 · 12 个小区', { exact: true })).toBeVisible({
      timeout: 60000,
    })
    await expect(page.locator('.crop-row .tree-badge')).toHaveText('12')
    await page.locator('.crop-row').click()
    await expect(page.locator('.crop-item')).toHaveCount(12)
    await expect(page.locator('.layer-row', { hasText: '小区影像' })).toHaveCount(0)
    await page
      .locator('.inspector-panel')
      .getByRole('button', { name: '关闭', exact: true })
      .click()
    await expect(page.locator('.plot-crop-count strong')).toHaveText('12')
    await page.locator('.ribbon-body').getByRole('button', { name: '重采样', exact: true }).click()
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()
    await expect(tool.locator('.unit')).toHaveText('m')
    await tool.getByRole('textbox', { name: '名称', exact: true }).fill('重采样产物')
    await tool.getByRole('spinbutton', { name: '分辨率', exact: true }).fill('0.1')
    const selectionBeforeJob = await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      return useWorkbench().datasetId
    })
    const submissionKeys: string[] = []
    let acceptedJob = ''
    await page.route('**/api/v1/jobs', async (route) => {
      if (route.request().method() !== 'POST') {
        await route.continue()
        return
      }
      submissionKeys.push(route.request().headers()['idempotency-key'])
      if (submissionKeys.length === 1) {
        const accepted = await route.fetch()
        expect(accepted.ok()).toBe(true)
        acceptedJob = (await accepted.json()).id
        await route.abort('failed')
      } else await route.continue()
    })
    await tool.getByRole('button', { name: '运行', exact: true }).click()
    await expect.poll(() => acceptedJob).not.toBe('')
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()
    await tool.getByRole('button', { name: '运行', exact: true }).click()
    await expect(tool).toHaveCount(0)
    await page.unroute('**/api/v1/jobs')
    expect(submissionKeys).toHaveLength(2)
    expect(submissionKeys[0]).toBeTruthy()
    expect(submissionKeys[1]).toBe(submissionKeys[0])
    expect(
      await page.evaluate(async () => {
        const connection = await window.yzpt.backend()
        const response = await fetch(connection.baseUrl + '/api/v1/jobs', { headers: { Authorization: `Bearer ${connection.token}` } })
        if (!response.ok) throw new Error(`Job query failed: ${response.status}`)
        return (await response.json())
          .filter((job: any) => job.params.name === '重采样产物')
          .map((job: any) => job.id)
      }),
    ).toEqual([acceptedJob])
    await expect(page.locator('.layer-row', { hasText: '重采样产物' })).toBeVisible({
      timeout: 60000,
    })
    expect(
      await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        return useWorkbench().datasetId
      }),
    ).toBe(selectionBeforeJob)
    await page.locator('.layer-row', { hasText: '重采样产物' }).click()
    await expect(page.locator('.layer-row.active')).toContainText('重采样产物', { timeout: 60000 })
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '标准统一', exact: true })
      .click()
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()
    await expect(tool.locator('.unit')).toHaveText('m')
    await tool.getByRole('combobox', { name: '坐标系', exact: true }).fill('4269')
    await page.getByRole('option', { name: 'EPSG:4269 · NAD83', exact: true }).click()
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()
    await expect(tool.locator('.unit')).toHaveText('°')
    const degreeResolution = Number(
      await tool.getByRole('spinbutton', { name: '分辨率', exact: true }).inputValue(),
    )
    expect(degreeResolution).toBeGreaterThan(0)
    expect(degreeResolution).toBeLessThan(0.0001)
    await tool.getByRole('button', { name: '取消', exact: true }).last().click()
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '影像裁剪', exact: true })
      .click()
    await tool.getByRole('button', { name: '地图框选范围', exact: true }).click()
    await page.keyboard.press('Escape')
    await tool.getByRole('button', { name: '地图框选范围', exact: true }).click()
    await at(0.25, 0.25)
    await at(0.5, 0.55)
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()
    await tool.getByRole('button', { name: '取消', exact: true }).last().click()
    // A slow draft load must finish before edits can create undo/redo history.
    const draftUrl = '**/api/v1/tool-drafts/*/geometric'
    let releaseDraft!: () => void
    let draftRequested!: () => void
    const draftGate = new Promise<void>((resolve) => {
      releaseDraft = resolve
    })
    const draftRequest = new Promise<void>((resolve) => {
      draftRequested = resolve
    })
    await page.route(draftUrl, async (route) => {
      if (route.request().method() === 'GET') {
        draftRequested()
        await draftGate
      }
      await route.continue()
    })
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: /几何校正/ })
      .click()
    await draftRequest
    try {
      await expect(tool).toHaveCount(0)
    } finally {
      releaseDraft()
    }
    await expect(tool).toHaveAttribute('aria-label', '几何校正')
    await page.unroute(draftUrl)
    await expect(tool.getByRole('button', { name: '执行', exact: true })).toBeDisabled()
    await tool.getByRole('button', { name: '添加', exact: true }).click()
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(1)
    await tool.getByRole('button', { name: '撤销', exact: true }).click()
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(0)
    await tool.getByRole('button', { name: '重做', exact: true }).click()
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(1)
    await tool.getByRole('button', { name: '从地图取点', exact: true }).click()
    await at(0.5, 0.5)
    await expect(tool.getByRole('spinbutton', { name: '源 X 1', exact: true })).not.toHaveValue('0')
    await shot(page, 'desktop-m4-correction')
    await tool.getByRole('button', { name: '取消', exact: true }).last().click()
    await expect(tool).toHaveCount(0)
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: /几何校正/ })
      .click()
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(1)
    await tool.getByRole('button', { name: '取消', exact: true }).last().click()
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '数字小区', exact: true }).click()

    // Right-click a plot on the map: delete through the menu, then undo.
    await page.mouse.click(box.x + box.width * 0.4625, box.y + box.height * 0.46, {
      button: 'right',
    })
    await expect(menu.getByRole('menuitem', { name: '缩放至所选' })).toBeVisible()
    await shot(page, 'desktop-context-plot')
    await menu.getByRole('menuitem', { name: /删除/ }).click()
    await page.locator('.el-message-box').getByRole('button', { name: '删除', exact: true }).click()
    const plotBadge = page.locator('.layer-row', { hasText: '数字小区' }).locator('.tree-badge')
    await expect(plotBadge).toHaveText('11')
    await expect(page.locator('.el-message-box')).toBeHidden()
    await page.keyboard.press('Control+z')
    await expect(plotBadge).toHaveText('12')
    await page.locator('.layer-row', { hasText: '中文 测试影像' }).click({ button: 'right' })
    await expect(menu.getByRole('menuitem', { name: '缩放至图层' })).toBeVisible()
    await page.keyboard.press('Escape')
    await page.mouse.click(box.x + box.width * 0.05, box.y + box.height * 0.9, { button: 'right' })
    await expect(menu.getByRole('menuitem', { name: '复制坐标' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)

    // Attribute table edits flow through the undo history.
    await page.locator('.ribbon-body').getByRole('button', { name: '属性表', exact: true }).click()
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
    await page.getByRole('gridcell', { name: '修订小区', exact: true }).click({ button: 'right' })
    await expect(menu.getByRole('menuitem', { name: '复制编码' })).toBeVisible()
    await page.keyboard.press('Escape')
    await page.locator('.ag-header-select-all input').check()
    await expect(page.locator('.statusbar')).toContainText('已选 12')
    await expect(page.locator('.inspector-panel .selection-summary')).toContainText('已选 12')
    await page.locator('.ag-header-select-all input').uncheck()

    // Overview reflects the observation with plots and imagery.
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '视图' }).click()
    await page.locator('.ribbon-body').getByRole('button', { name: '概览', exact: true }).click()
    await expect(page.locator('.observation-card').first()).toContainText('12')
    await shot(page, 'desktop-overview')

    // Second observation inherits the plot layout.
    await page.locator('.doc-actions').getByRole('button', { name: '新建观测' }).click()
    await expect(modal.locator('.check-card')).toContainText('12 个小区')
    await modal.getByRole('textbox', { name: '名称', exact: true }).fill('第二次飞行')
    await modal.getByRole('button', { name: '创建', exact: true }).click()
    await expect(page.locator('.explorer .observation-row.active')).toContainText('第二次飞行')
    await expect(
      page.locator('.layer-row', { hasText: '数字小区' }).locator('.tree-badge'),
    ).toHaveText('12')

    await page.locator('.explorer .observation-row').first().click()
    await page.locator('.dv-tab', { hasText: '地图' }).click()
    await expect(page.locator('.map-canvas')).toBeVisible()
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
      await page.waitForTimeout(400)
      expect((await ribbonLabels()).every(Boolean)).toBe(true)
      await shot(page, `desktop-${width}-light`)
      await page.getByRole('button', { name: 'Agent', exact: true }).click()
      await expect(page.locator('.conversation')).toBeVisible()
      await page.locator('.shared-evidence .dv-tab', { hasText: '地图' }).click()
      await expect(page.locator('.shared-evidence .map-canvas')).toBeAttached()
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true)
      await shot(page, `agent-${width}-light`)
      await page.locator('.titlebar-button').click()
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
      await page.waitForTimeout(200)
      await shot(page, `agent-${width}-dark`)
      await page.locator('.titlebar-button').click()
      await page.getByRole('button', { name: 'Classic', exact: true }).click()
    }
    await page.locator('.explorer .observation-row', { hasText: '第二次飞行' }).click()
    await page.locator('.titlebar-button').click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.waitForTimeout(300)
    await shot(page, 'desktop-dark')
    await page.locator('.titlebar-button').click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

    // Backend crash recovery keeps the session.
    await page.reload()
    await expect(page.locator('.explorer .observation-row.active')).toContainText('第二次飞行')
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
    await expect(page.locator('.explorer .observation-row.active')).toContainText('第二次飞行')
    expect(errors).toEqual([])
    await app.close()
    app = await launch()
    const reopened = await app.firstWindow()
    await expect(reopened.locator('.explorer .observation-row.active')).toContainText('第二次飞行')
    await expect(
      reopened.locator('.layer-row', { hasText: '数字小区' }).locator('.tree-badge'),
    ).toHaveText('12')
  } finally {
    if (!page.isClosed()) {
      await shot(page, 'desktop-last-state').catch(() => undefined)
      console.log('renderer-errors', errors)
    }
    await app.close()
  }
})
