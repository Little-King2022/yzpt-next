import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { execFileSync } from 'node:child_process'
import { createServer } from 'node:http'
import { copyFile, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('CV Agent animates live reasoning and short replies without animating history', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-cv-stream-'))
  const examples = join(directory, 'no-examples')
  await mkdir(examples)
  let startReasoning!: () => void
  let finishAnswer!: () => void
  let finishTurnChunk!: () => void
  const reasoning = new Promise<void>((done) => { startReasoning = done })
  const answer = new Promise<void>((done) => { finishAnswer = done })
  const turnChunk = new Promise<void>((done) => { finishTurnChunk = done })
  const provider = createServer(async (request, response) => {
    const chunks: Buffer[] = []
    for await (const chunk of request) chunks.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    const chunk = (delta: object, finish: string | null = null) =>
      `data: ${JSON.stringify({ id: 'cv-stream', object: 'chat.completion.chunk', created: 1,
        model: 'fixture', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`
    if (!body.stream || JSON.stringify(body.messages).includes('Name this conversation')) {
      if (body.stream) {
        response.writeHead(200, { 'Content-Type': 'text/event-stream' })
        response.end(chunk({ role: 'assistant', content: '阶段检查' }) + chunk({}, 'stop') + 'data: [DONE]\n\n')
      } else {
        response.writeHead(200, { 'Content-Type': 'application/json' })
        response.end(JSON.stringify({ id: 'title', object: 'chat.completion', created: 1, model: 'fixture',
          choices: [{ index: 0, message: { role: 'assistant', content: '阶段检查' }, finish_reason: 'stop' }] }))
      }
      return
    }
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.flushHeaders()
    await reasoning
    response.write(chunk({ role: 'assistant', reasoning_content: '检查模型工坊当前任务。' }))
    // Pydantic AI classifies the role and first thinking delta before reading the next frame.
    response.write(chunk({ reasoning_content: '核对数据和划分状态。' }))
    await answer
    response.end(chunk({ content: '请先确认数据集已划分，再开始模型训练。' }) + chunk({}, 'stop') + 'data: [DONE]\n\n')
  })
  await new Promise<void>((done) => provider.listen(0, '127.0.0.1', done))
  const { port } = provider.address() as { port: number }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
      YZPT_CV_EXAMPLES: examples,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'full')
    const connection = await page.evaluate(() => window.yzpt.backend())
    const headers = { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' }
    const config = await fetch(connection.baseUrl + '/api/v1/agent/profiles', {
      method: 'PUT', headers,
      body: JSON.stringify({
        active_profile_id: 'fixture',
        profiles: [{ id: 'fixture', name: 'Fixture', provider: 'openai-compatible',
          base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture',
          models: [{ model_id: 'fixture', show_reasoning: true }] }],
      }),
    })
    expect(config.ok).toBe(true)
    const task = await fetch(connection.baseUrl + '/api/v1/cv/tasks', {
      method: 'POST', headers,
      body: JSON.stringify({ name: '麦穗检测', task_type: 'object_detection', classes: ['麦穗'] }),
    })
    expect(task.ok).toBe(true)
    await page.reload()
    await page.locator('[data-nav="modelops"]').click()
    const chat = page.locator('.cv-agent-main')
    const composer = chat.locator('textarea')
    await expect(composer).toBeEnabled()
    const observeReplyAnimation = () => {
      document.addEventListener('animationstart', (event) => {
        if (event.animationName === 'stream-fresh-in')
          document.documentElement.dataset.replyAnimated = 'true'
      })
    }
    await page.evaluate(observeReplyAnimation)
    await composer.fill('检查当前任务。')
    await composer.press('Enter')
    await expect(chat.locator('.thinking-label')).toHaveCSS('animation-name', 'agent-shimmer')
    startReasoning()
    await expect(chat.locator('.spine.live .spine-title')).toHaveCSS('animation-name', 'agent-shimmer')
    const dot = chat.locator('.head-icon.live .thinking-orbit circle').first()
    await expect(dot).toBeVisible()
    const firstX = await dot.getAttribute('cx')
    await expect(dot).not.toHaveAttribute('cx', firstX!)
    finishAnswer()
    await expect(page.locator('html')).toHaveAttribute('data-reply-animated', 'true')
    await expect(chat.locator('.markdown-body')).toHaveText('请先确认数据集已划分，再开始模型训练。')
    await expect(chat.locator('.thinking-label, .spine.live')).toHaveCount(0)
    await expect(chat.locator('.markdown-response.revealing')).toHaveCount(0)

    await page.addInitScript(observeReplyAnimation)
    await page.reload()
    await page.locator('[data-nav="modelops"]').click()
    await expect(chat.locator('.markdown-body')).toHaveText('请先确认数据集已划分，再开始模型训练。')
    await expect(chat.locator('.markdown-response.revealing, .spine.live')).toHaveCount(0)
    await expect(page.locator('html')).not.toHaveAttribute('data-reply-animated', 'true')

    // The first turn view can still be loading when a fast reply finishes.
    await page.route(/\/src\/agentic\/AgentTurn\.vue(?:\?|$)/, async (route) => {
      await turnChunk
      await route.continue()
    }, { times: 1 })
    await page.reload()
    await page.locator('[data-nav="modelops"]').click()
    await expect(composer).toBeEnabled()
    await composer.fill('再次检查当前任务。')
    await composer.press('Enter')
    await expect.poll(() => page.evaluate(async () => {
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      const agent = useAgent()
      const latest = agent.turns.at(-1)
      return latest?.prompt === '再次检查当前任务。' && agent.transcript(latest.id).status === 'finished'
    })).toBe(true)
    await expect(chat.locator('.markdown-body')).toHaveCount(0)
    finishTurnChunk()
    await expect(chat.locator('.markdown-body')).toHaveCount(2)
    await expect(page.locator('html')).toHaveAttribute('data-reply-animated', 'true')
  } finally {
    startReasoning()
    finishAnswer()
    finishTurnChunk()
    await app.close()
    provider.closeAllConnections()
    await new Promise<void>((done) => provider.close(() => done()))
    await rm(directory, { recursive: true, force: true })
  }
})

/** Model workshop (D-70): Agentic page, task creation, stage board, CV dock and Classic document. */
test('model workshop opens in Agentic and Classic with the same task', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-modelops-'))
  const runtime = join(directory, 'no-cv-runtime')
  await mkdir(runtime)
  const examples = join(directory, 'no-examples')
  await mkdir(examples)
  const source = join(directory, '外部 数据集')
  await mkdir(join(source, 'images'), { recursive: true })
  await mkdir(join(source, 'labels'), { recursive: true })
  await writeFile(join(source, 'data.yaml'), 'path: .\ntrain: images\nnames:\n  0: 麦穗\n')
  await copyFile(
    resolve('../../resources/examples/modelops/gwhd-wheat-heads/dataset/images/gwhd_00000.jpg'),
    join(source, 'images', 'plotA_01.jpg'),
  )
  await writeFile(join(source, 'labels', 'plotA_01.txt'), '0 0.5 0.5 0.001 0.001\n')
  const screenshots = resolve('../../artifacts/modelops')
  await mkdir(screenshots, { recursive: true })
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
      YZPT_CV_RUNTIME: runtime,
      YZPT_CV_EXAMPLES: examples,
    },
  })
  const errors: string[] = []
  try {
    const page = await workbenchWindow(app)
    page.on('pageerror', (error) => errors.push(error.message))
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })

    await page.locator('[data-nav="modelops"]').click()
    const body = page.locator('.workshop-body')
    await expect(body.getByText('暂无建模任务')).toBeVisible()
    await expect(page.locator('.cv-agent-main .composer')).toHaveCount(0)
    await expect(body.locator('.runtime')).toContainText('未安装')
    await body.getByRole('button', { name: '新建任务' }).click()
    const dialog = page.getByRole('dialog', { name: '新建任务' })
    await dialog.getByRole('textbox').first().fill('麦穗检测')
    await dialog.getByRole('textbox').nth(1).fill('麦穗')
    await dialog.getByRole('button', { name: '创建', exact: true }).click()
    await expect(dialog).toHaveCount(0)

    await expect(body.locator('h2')).toHaveText('麦穗检测')
    await expect(body.locator('.view-tabs button[role="tab"]')).toHaveCount(5)
    await expect(body.locator('.workflow-wip[data-wip="monitoring"]')).toContainText('开发中')
    await expect(body.locator('.hero-card')).toContainText('麦穗')
    await expect(body.locator('.discovery-view')).toContainText('缺少带真实标签的数据集')
    await expect(page.locator('.workshop-sidebar .task-row')).toHaveCount(1)
    await expect(page.locator('.workshop-sidebar .task-row')).toContainText('待数据')
    await expect(page.locator('.cv-agent-main')).toBeVisible()
    await expect(page.locator('.cv-agent-main .agentic-empty')).toContainText('CV Agent')
    await expect(page.locator('.cv-agent-main .cv-starters .button')).toHaveCount(3)
    await expect(
      page.locator('.cv-agent-main textarea, .cv-agent-main [contenteditable]').first(),
    ).toBeVisible()
    const dock = page.locator('.workspace-dock')
    await expect(dock).toBeVisible()
    await page.getByRole('button', { name: '展开工作区' }).click()
    await expect(page.locator('.cv-agent-main')).toBeHidden()
    await page.getByRole('button', { name: '恢复双栏' }).click()
    await expect(page.locator('.cv-agent-main')).toBeVisible()
    await page.getByRole('button', { name: '隐藏任务工作区' }).click()
    await expect(dock).toBeHidden()
    await page.getByRole('button', { name: '显示任务工作区' }).click()
    await expect(dock.locator('h2')).toHaveText('麦穗检测')
    const handle = page.getByRole('separator', { name: '任务工作区' })
    const width = Number(await handle.getAttribute('aria-valuenow'))
    await handle.press('ArrowRight')
    await expect(handle).toHaveAttribute('aria-valuenow', String(width - 16))
    const bounds = (await handle.boundingBox())!
    const x = bounds.x + bounds.width / 2
    const y = bounds.y + bounds.height / 2
    const before = (await dock.boundingBox())!.width
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 48, y, { steps: 8 })
    await expect(handle).toHaveClass(/is-resizing/)
    await expect(handle).toHaveAttribute('aria-valuenow', String(width - 16))
    expect((await dock.boundingBox())!.width).toBe(before)
    await page.mouse.up()
    await expect(handle).not.toHaveClass(/is-resizing/)
    await expect(handle).toHaveAttribute('aria-valuenow', String(width - 64))
    await app.evaluate(({ dialog }, selected) => {
      const state = globalThis as typeof globalThis & { __yzptDialogProperties?: string[] }
      dialog.showOpenDialog = (async (...args: unknown[]) => {
        const options = args.at(-1) as { properties?: string[] }
        state.__yzptDialogProperties = options.properties
        return { canceled: false, filePaths: [selected] }
      }) as typeof dialog.showOpenDialog
    }, source)
    const composer = page.locator('.cv-agent-main textarea').first()
    await page.getByRole('button', { name: '添加数据目录', exact: true }).click()
    await expect(composer).toHaveValue(source)
    expect(
      await app.evaluate(() => {
        const state = globalThis as typeof globalThis & { __yzptDialogProperties?: string[] }
        return state.__yzptDialogProperties
      }),
    ).toContain('openDirectory')
    await page.locator('[data-nav="modelops-library"]').click()
    await expect(body.locator('h2')).toHaveText('模型库')
    await page.locator('.workshop-sidebar .task-row').first().click()
    await expect(body.locator('h2')).toHaveText('麦穗检测')
    for (const tab of ['训练', '验证与注册', '数据', '概览']) {
      await body.getByRole('tab', { name: new RegExp(tab) }).click()
      await expect(body.getByRole('tab', { name: new RegExp(tab) })).toHaveAttribute('aria-selected', 'true')
    }
    await body.getByRole('tab', { name: /^数据/ }).click()
    await body.getByRole('button', { name: '导入数据集' }).click()
    const importDialog = page.getByRole('dialog', { name: '导入数据集' })
    const sourceInput = importDialog.getByRole('textbox', { name: '数据目录' })
    await sourceInput.fill(source)
    await sourceInput.press('Tab')
    await expect(importDialog.getByText('格式匹配', { exact: true })).toBeVisible({
      timeout: 30_000,
    })
    await expect(importDialog).toContainText('图像 1')
    await importDialog.getByRole('button', { name: '导入数据集', exact: true }).click()
    await expect(importDialog).toHaveCount(0)
    await expect(body.locator('.dataset-card')).toHaveCount(1, { timeout: 30_000 })
    await expect(body.locator('[data-dataset-preview] .sample-card')).toHaveCount(1, {
      timeout: 30_000,
    })
    await expect(body.locator('[data-dataset-preview] img')).toBeVisible()
    await body.locator('[data-dataset-preview]').getByRole('button', { name: '标注层' }).click()
    await expect(body.locator('[data-dataset-preview]').getByRole('button', { name: '原图' })).toBeVisible()
    await body.locator('[data-dataset-preview]').getByRole('button', { name: '原图' }).click()
    await body.locator('[data-dataset-preview] .sample-card').first().click()
    const lightbox = page.locator('.sample-lightbox-dialog')
    await expect(lightbox).toBeVisible()
    await expect(lightbox.getByRole('button', { name: '去标注修正' })).toBeVisible()
    await lightbox.getByRole('button', { name: '放大' }).click()
    await expect(lightbox.locator('.zoom-readout')).toHaveText('125%')
    await lightbox.getByRole('button', { name: '标注层' }).click()
    await expect(lightbox.getByRole('button', { name: '原图' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(lightbox).toBeHidden()
    await body.getByRole('button', { name: '冻结并划分' }).click()
    const splitDialog = page.getByRole('dialog', { name: '冻结并划分' })
    await expect(splitDialog).toContainText('分组数少于 3')
    await expect(splitDialog.getByRole('button', { name: '确认创建划分' })).toBeDisabled()
    await splitDialog.getByRole('button', { name: '取消', exact: true }).click()
    await body.getByRole('tab', { name: /^标注/ }).click()
    await body.getByRole('button', { name: '新建需求' }).click()
    const annotationSpec = page.getByRole('dialog', { name: '标注需求' })
    await annotationSpec.getByLabel('类别定义').fill('成熟小麦穗')
    await annotationSpec.getByLabel('英文主提示').fill('wheat head')
    await annotationSpec.getByLabel('英文备选提示').fill('wheat ear')
    await annotationSpec.getByLabel('目标数量').fill('10')
    await annotationSpec.getByRole('button', { name: '保存需求' }).click()
    await expect(annotationSpec).toHaveCount(0)
    await body.getByText('SAM 3 参数', { exact: true }).click()
    await body.getByLabel('分数阈值').fill('0.3')
    await body.getByLabel('掩膜阈值').fill('0.6')
    await expect(body.getByLabel('分数阈值')).toHaveValue('0.3')
    await body.getByText('SAM 3 参数', { exact: true }).click()
    await body.getByRole('button', { name: '编辑需求' }).click()
    await expect(annotationSpec.getByLabel('英文主提示')).toHaveValue('wheat head')
    await expect(annotationSpec.getByLabel('英文备选提示')).toHaveValue('wheat ear')
    await annotationSpec.getByRole('button', { name: '取消', exact: true }).click()
    await body.getByRole('button', { name: '检查标注', exact: true }).click()
    await expect(body.locator('.issue-chips')).toBeVisible({ timeout: 30000 })
    await expect(body.locator('.inspector-panel').getByRole('option', { name: /目标过小/ })).toBeVisible()
    await expect(body.locator('.queue-item').first()).toContainText('.jpg')
    await body.getByRole('button', { name: /目标过小/ }).click({ timeout: 30000 })
    await body.locator('.review-tools').getByRole('button', { name: '标注层' }).click()
    await expect(body.locator('.review-tools').getByRole('button', { name: '原图' })).toBeVisible()
    await body.locator('.review-tools').getByRole('button', { name: '原图' }).click()
    await body.locator('.inspector-panel').getByRole('tab', { name: /当前目标/ }).click()
    await expect(body.locator('.object-item')).toHaveCount(1)
    await body.locator('.inspector-panel').getByRole('tab', { name: /审核队列/ }).click()
    await body.getByRole('button', { name: '拒绝', exact: true }).click()
    await body.getByRole('button', { name: '适应画布' }).click()
    const canvas = body.getByRole('region', { name: '标注画布' })
    await body.getByRole('button', { name: '矩形框' }).click()
    const mapBounds = (await canvas.boundingBox())!
    await canvas.click({ position: { x: mapBounds.width * 0.4, y: mapBounds.height * 0.4 } })
    await canvas.click({ position: { x: mapBounds.width * 0.6, y: mapBounds.height * 0.6 } })
    await expect(body.getByRole('combobox', { name: '目标' }).locator('option')).toHaveCount(3)
    await body.getByRole('button', { name: '保存修订' }).click()
    await expect(body.locator('.revision-line')).toContainText('r3')
    await body.getByRole('button', { name: '冻结快照' }).click()
    await expect(page.getByText('快照已冻结', { exact: true })).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'annotation-review.png') })
    await body.getByRole('tab', { name: /^概览/ }).click()
    await expect(body.locator('.ai-advice')).toContainText('AI 建议')
    await expect(body.locator('.ai-advice').getByRole('button', { name: '配置模型' })).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'agentic-workshop.png') })

    // The workshop task is global: the Classic document lists the same task without the CV dock.
    await page.locator('[data-nav="modelops"]').click()
    await expect(page.locator('.modelops-page')).toHaveCount(0)
    const task = await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      return unwrap(await api().GET('/api/v1/cv/tasks'))
    })
    expect(task.map((item: { name: string }) => item.name)).toEqual(['麦穗检测'])
    await page.evaluate(async (id: string) => {
      const { useAgentic } = await import('/src/agentic/workspace.ts' as string)
      useAgentic().openEntity('cv_task', id)
    }, task[0].id)
    await expect(page.locator('.modelops-page h2')).toHaveText('麦穗检测')
    expect(errors).toEqual([])
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})

test('review editor saves a first polygon on unlabelled project crops', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-review-project-'))
  const project = join(directory, '中文 项目')
  const raster = join(directory, '中文 影像.tif')
  await mkdir(project)
  execFileSync(
    resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
    [resolve('../../backend/tests/create_fixture.py'), raster],
    { env: { ...process.env, PYTHONUTF8: '1' } },
  )
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
      YZPT_CV_EXAMPLES: join(directory, 'no-examples'),
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    const choose = (path: string) => app.evaluate(({ dialog }, file) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [file] })
    }, path)
    await choose(project)
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const [path] = await window.yzpt.dialogs.open('directory')
      await useWorkbench().newWorkspace({ path, name: 'test_project', region_code: '320682' })
    })
    const connection = await page.evaluate(() => window.yzpt.backend())
    const rest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(connection.baseUrl + '/api/v1' + path, {
        method,
        headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      expect(response.ok, await response.clone().text()).toBe(true)
      return response.json()
    }
    const experiment = await rest('/experiments', 'POST', { code: 'W01', name: '小麦试验' })
    const sensors = await rest('/sensors')
    const observation = await rest('/observations', 'POST', {
      experiment_id: experiment.id, sensor_profile_id: sensors[0].id,
      name: '抽穗期', observed_at: '2026-10-01T00:00:00Z',
    })
    const field = await rest('/fields', 'POST', {
      observation_id: observation.id, code: 'F01', name: '田块', crs: 'EPSG:32650',
    })
    await rest('/plots:batch', 'POST', {
      observation_id: observation.id, field_id: field.id, crs: 'EPSG:32650',
      features: [{ geometry: { type: 'Polygon', coordinates: [[
        [500005, 3299995], [500023.3, 3299995], [500023.3, 3299970.45],
        [500005, 3299970.45], [500005, 3299995],
      ]] } }],
    })
    await choose(raster)
    await page.evaluate(() => window.yzpt.dialogs.open('raster'))
    const rasterJob = await rest('/datasets:import', 'POST', {
      path: raster, observation_id: observation.id, kind: 'raster',
    })
    await expect.poll(async () => (await rest('/jobs')).find(
      (job: { id: string }) => job.id === rasterJob.id,
    )?.state, { timeout: 30000 }).toBe('succeeded')

    const task = await rest('/cv/tasks', 'POST', {
      name: '穗实例分割', task_type: 'instance_segmentation', classes: [],
    })
    await rest(`/cv/tasks/${task.id}/annotation-spec`, 'PUT', {
      geometry: 'polygon', classes: [{ name: '穗', prompt: 'wheat head' }],
    })
    await page.locator('[data-nav="modelops"]').click()
    const body = page.locator('.workshop-body')
    await body.getByRole('tab', { name: /^数据/ }).click()
    await body.getByRole('button', { name: '导入数据集' }).click()
    const dialog = page.getByRole('dialog', { name: '导入数据集' })
    await dialog.getByRole('combobox', { name: '数据来源' }).click()
    await page.getByRole('option', { name: '育种项目' }).click()
    await expect(dialog.getByRole('combobox', { name: '项目目录' })).toContainText('中文 项目')
    const datasetName = dialog.getByRole('textbox', { name: '数据集名称' })
    await expect(datasetName).toHaveValue('抽穗期 小区裁剪')
    const pickDerivation = async (label: string) => {
      await dialog.getByRole('combobox', { name: '派生方式' }).click()
      await page.getByRole('option', { name: label }).click()
    }
    await pickDerivation('正射切片')
    await expect(datasetName).toHaveValue('抽穗期 正射切片')
    await datasetName.fill('手工命名')
    await pickDerivation('小区裁剪')
    await expect(datasetName).toHaveValue('手工命名')
    await datasetName.fill('抽穗期 小区裁剪')
    await dialog.getByRole('button', { name: '预检', exact: true }).click()
    await expect(dialog.getByText('格式匹配', { exact: true })).toBeVisible()
    await dialog.getByRole('button', { name: '导入数据集', exact: true }).click()
    await expect(body.locator('.dataset-card')).toContainText('抽穗期 小区裁剪', { timeout: 30000 })
    const dataset = (await rest(`/cv/tasks/${task.id}`)).datasets[0]
    expect(dataset.data.classes).toEqual([])
    const endpoint = `/cv/datasets/${dataset.id}/annotation`
    const [sample] = (await rest(`${endpoint}/sampling`)).samples

    await body.getByRole('tab', { name: /^标注/ }).click()
    await expect(body.getByRole('button', { name: '穗', exact: true })).toHaveAttribute('aria-pressed', 'true')
    const canvas = body.getByRole('region', { name: '标注画布' })
    await body.getByRole('button', { name: '适应画布' }).click()
    const bounds = (await canvas.boundingBox())!
    const drawPolygon = async (points: number[][]) => {
      await body.getByRole('button', { name: '多边形' }).click()
      for (const [x, y] of [...points, points[0]])
        await canvas.click({ position: { x: bounds.width * x, y: bounds.height * y } })
    }
    const save = body.getByRole('button', { name: '保存修订' })
    await drawPolygon([[0.92, 0.36], [0.97, 0.48], [0.92, 0.62]])
    await expect(body.getByRole('status').getByText('标注问题 1')).toBeVisible()
    await expect(body.locator('.review-footer .status-tag.failed').getByText('多边形无效')).toBeVisible()
    await expect(save).toBeDisabled()
    await body.getByRole('button', { name: '拒绝', exact: true }).click()
    await expect(body.getByText('标注问题 1')).toHaveCount(0)
    await drawPolygon([[0.46, 0.34], [0.94, 0.48], [0.5, 0.65]])
    await expect(save).toBeEnabled()
    await save.click()
    await expect(body.locator('.revision-line')).toContainText('r2')
    const frame = await rest(`${endpoint}/images/${sample.id}`)
    expect(frame.classes).toEqual(['穗'])
    expect(frame.objects[0].polygon.some(([x]: [number, number]) => x === sample.width)).toBe(true)

    await body.getByRole('button', { name: '编辑需求' }).click()
    const spec = page.getByRole('dialog', { name: '标注需求' })
    await spec.getByRole('textbox', { name: '类别', exact: true }).fill('叶')
    await spec.getByRole('button', { name: '保存需求' }).click()
    await expect(body.getByRole('status').getByText(/类别不匹配.*穗.*叶/)).toBeVisible()
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})

/** The bundled example appears once, can be deleted like any task and added back on request. */
test('bundled example is installed once, deletable and re-addable', async () => {
  test.setTimeout(150000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-modelops-example-'))
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await page.locator('[data-nav="modelops"]').click()
    const rows = page.locator('.workshop-sidebar .task-entry')
    await expect(rows).toHaveCount(1, { timeout: 60000 })
    await expect(rows.first()).toContainText('示例')
    const body = page.locator('.workshop-body')
    await expect(body.locator('[data-stage-state="done"]')).toHaveCount(3, { timeout: 30000 })
    await body.getByRole('tab', { name: /^验证与注册/ }).click()
    await expect(body.locator('.metric').first()).toContainText('mAP50')
    await page.screenshot({
      path: join(resolve('../../artifacts/modelops'), 'example-evaluation.png'),
    })

    await rows.first().hover()
    await rows.first().locator('.task-delete').click()
    const confirmation = page.getByRole('alertdialog')
    await confirmation.getByRole('button', { name: '删除', exact: true }).click()
    await expect(rows).toHaveCount(0)
    // Reopening the workshop does not bring a deleted example back.
    await page.locator('[data-nav="modelops"]').click()
    await page.locator('[data-nav="modelops"]').click()
    await expect(page.locator('.workshop-body').getByText('暂无建模任务')).toBeVisible()
    await expect(rows).toHaveCount(0)
    await page.locator('.cv-task-list .add-example').click()
    await expect(rows).toHaveCount(1, { timeout: 60000 })
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})

test('model library and task list follow outside changes and offer manual deletes', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-modelops-library-'))
  const runtime = join(directory, 'no-cv-runtime')
  await mkdir(runtime)
  const examples = join(directory, 'no-examples')
  await mkdir(examples)
  const library = join(directory, 'models')
  for (const id of ['old-model-v1', 'default-model-v1', 'external-model-v1']) {
    await mkdir(join(library, id), { recursive: true })
    await writeFile(join(library, id, 'model.onnx'), 'onnx')
    await writeFile(
      join(library, id, 'model.json'),
      JSON.stringify({
        id,
        name: `${id} 模型`,
        task: 'tiller_detection',
        file: 'model.onnx',
        sha256: '0'.repeat(64),
        source: 'e2e',
      }),
    )
  }
  await writeFile(
    join(library, 'defaults.json'),
    JSON.stringify({ defaults: { 'legacy:tiller_count': 'default-model-v1' }, history: [] }),
  )
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
      YZPT_CV_RUNTIME: runtime,
      YZPT_CV_EXAMPLES: examples,
    },
  })
  const errors: string[] = []
  try {
    const page = await workbenchWindow(app)
    page.on('pageerror', (error) => errors.push(error.message))
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await page.locator('[data-nav="modelops"]').click()
    const body = page.locator('.workshop-body')
    await expect(body.getByText('暂无建模任务')).toBeVisible()
    await page.locator('[data-nav="modelops-library"]').click()
    await expect(body.locator('h2')).toHaveText('模型库')

    const remove = (id: string) => body.locator(`.model-delete[data-model="${id}"]`)
    // Only user versions are deletable; a current default names its slot instead.
    await expect(body.locator('.model-delete')).toHaveCount(3)
    await expect(remove('default-model-v1')).toBeDisabled()
    await expect(remove('default-model-v1')).toHaveAttribute('title', /茎蘖模型检测/)
    await remove('old-model-v1').click()
    const confirmation = page.getByRole('alertdialog')
    await expect(confirmation).toContainText('old-model-v1 模型')
    await confirmation.getByRole('button', { name: '删除', exact: true }).click()
    await expect(remove('old-model-v1')).toHaveCount(0)

    // Another surface (project route, CV Agent or MCP) changes the library and the tasks.
    const call = (path: string, method: string, body?: unknown) =>
      page.evaluate(
        async ({ path, method, body }) => {
          const { baseUrl, token } = await window.yzpt.backend()
          const response = await fetch(baseUrl + path, {
            method,
            headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
            body: body === undefined ? undefined : JSON.stringify(body),
          })
          return response.status
        },
        { path, method, body },
      )
    let started = Date.now()
    expect(await call('/api/v1/models/external-model-v1', 'DELETE')).toBe(204)
    await expect(remove('external-model-v1')).toHaveCount(0, { timeout: 5000 })
    const libraryLag = Date.now() - started
    started = Date.now()
    expect(
      await call('/api/v1/cv/tasks', 'POST', {
        name: '外部任务',
        task_type: 'object_detection',
        classes: ['麦穗'],
      }),
    ).toBe(200)
    const rows = page.locator('.workshop-sidebar .task-entry')
    await expect(rows).toHaveCount(1, { timeout: 5000 })
    const taskLag = Date.now() - started
    console.log(`live refresh: library ${libraryLag} ms, task list ${taskLag} ms`)

    await rows.first().hover()
    await rows.first().locator('.task-archive').click()
    await expect(rows).toHaveCount(0)
    const archived = page.locator('.workshop-sidebar .archived-group')
    await expect(archived.locator('summary')).toContainText('1')
    await archived.locator('summary').click()
    const entry = archived.locator('.archived-entry', { hasText: '外部任务' })
    await entry.hover()
    await entry.locator('.task-restore').click()
    await expect(rows).toHaveCount(1)
    await expect(archived).toHaveCount(0)
    await expect(body.locator('h2')).toHaveText('外部任务')
    expect(errors).toEqual([])
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})
