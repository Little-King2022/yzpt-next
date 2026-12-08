import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { serveRecommendations } from './recommendationFixture'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('provider deletion confirmation stays above model settings', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-remove-provider-'))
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
    const settings = page.locator('.settings-dialog')
    const openModels = async () => {
      await page.keyboard.press('ControlOrMeta+,')
      await settings.getByRole('tab', { name: '模型', exact: true }).click()
    }
    await openModels()

    const name = '待删除测试供应商'
    const provider = settings.getByRole('button', { name: new RegExp(name) })
    const save = settings.getByRole('button', { name: '保存', exact: true })
    await settings.getByRole('button', { name: '添加供应商' }).click()
    const nameField = settings.getByRole('textbox', { name: '供应商名称' })
    await nameField.fill(name)
    await expect(nameField).toBeFocused()
    await page.keyboard.press('Enter')
    await save.click()
    await expect(save).toBeDisabled()
    await expect(provider).toBeVisible()

    await settings.getByRole('button', { name: '供应商名称', exact: true }).click()
    const remove = settings.getByRole('button', { name: '删除供应商', exact: true })
    const confirmation = page.getByRole('alertdialog', { name: `删除供应商「${name}」？` })
    const confirm = confirmation.getByRole('button', { name: '确认', exact: true })
    await remove.click()
    await expect(confirm).toBeFocused()
    const layer = (element: Element) => Number(getComputedStyle(element).zIndex)
    expect(await page.locator('.confirm-overlay').evaluate(layer)).toBeGreaterThan(
      await settings.evaluate(layer),
    )
    expect(await confirmation.evaluate(layer)).toBeGreaterThan(
      await page.locator('.confirm-overlay').evaluate(layer),
    )
    await confirmation.getByRole('button', { name: '取消', exact: true }).click({ timeout: 5000 })
    await expect(confirmation).toHaveCount(0)
    await expect(provider).toBeVisible()

    await remove.click()
    await confirm.click()
    await expect(confirmation).toHaveCount(0)
    await expect(provider).toHaveCount(0)
    await save.click()
    await expect(save).toBeDisabled()
    await expect(settings.locator('.settings-head .chip')).toHaveCount(0)
    await page.reload()
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    await openModels()
    await expect(settings.getByRole('button', { name: /OpenAI/ })).toBeVisible()
    await expect(provider).toHaveCount(0)
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})

test('configures independent provider profiles and imports a real HTTP model catalog', async ({}, testInfo) => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-model-settings-'))
  const testKey = 'synthetic-profile-ui-key'
  const calls: { model: string; authorized: boolean }[] = []
  let finishFirstRun!: () => void
  const firstRun = new Promise<void>((done) => { finishFirstRun = done })
  const catalog = createServer(async (request, response) => {
    if (request.url === '/v1/chat/completions' && request.method === 'POST') {
      let json = ''
      for await (const chunk of request) json += String(chunk)
      const body = JSON.parse(json)
      if (serveRecommendations(body, response)) return
      if (JSON.stringify(body.messages).includes('核对本轮模型'))
        calls.push({
          model: body.model,
          authorized: request.headers.authorization === `Bearer ${testKey}`,
        })
      if (body.model === 'catalog-text' && body.tools?.length &&
          JSON.stringify(body.messages).includes('核对本轮模型 A')) await firstRun
      const completion = {
        id: 'picker-fixture',
        object: 'chat.completion.chunk',
        created: 1,
        model: body.model,
      }
      response.writeHead(200, { 'Content-Type': 'text/event-stream' })
      response.write(
        `data: ${JSON.stringify({ ...completion, choices: [{ index: 0, delta: { role: 'assistant', content: '模型已确认' }, finish_reason: null }] })}\n\n`,
      )
      response.end(
        `data: ${JSON.stringify({ ...completion, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }], usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 } })}\n\ndata: [DONE]\n\n`,
      )
      return
    }
    if (request.url !== '/v1/models') return response.writeHead(404).end()
    if (request.headers.authorization !== `Bearer ${testKey}`) return response.writeHead(401).end()
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({ data: [{ id: 'catalog-text' }, { id: 'catalog-vision' }] }))
  })
  catalog.listen(0, '127.0.0.1')
  await once(catalog, 'listening')
  const endpoint = `http://127.0.0.1:${(catalog.address() as { port: number }).port}/v1`
  const launch = () => electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
    },
  })
  let app = await launch()
  let page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const dialog = page.locator('.settings-dialog')
  const providers = dialog.getByRole('complementary', { name: '供应商' })
  const addProvider = providers.getByRole('button', { name: '添加供应商' })
  const save = dialog.getByRole('button', { name: '保存', exact: true })
  const open = async () => {
    await page.keyboard.press('ControlOrMeta+,')
    await dialog.getByRole('tab', { name: '模型', exact: true }).click()
    await expect(addProvider).toBeVisible()
  }
  const add = async (name: string) => {
    await addProvider.click()
    const input = dialog.getByRole('textbox', { name: '供应商名称' })
    await input.fill(name)
    await input.press('Enter')
    await dialog.getByRole('textbox', { name: 'API 地址' }).fill(endpoint)
  }
  const commit = async () => {
    await save.click()
    await expect(save).toBeDisabled()
    await expect(dialog.locator('.model-grid')).toBeEnabled()
  }
  try {
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30000 })
    await open()
    const presets = [
      ['OpenAI', 'https://api.openai.com/v1'],
      ['DeepSeek', 'https://api.deepseek.com'],
      ['MiniMax', 'https://api.minimax.cn/v1'],
    ]
    for (const [name, address] of presets) {
      await providers.getByRole('button', { name: new RegExp(name) }).click()
      await expect(dialog.getByRole('textbox', { name: 'API 地址' })).toHaveValue(address)
      await expect(dialog.getByRole('switch', { name: '用于 Agentic' })).not.toBeChecked()
      await expect(dialog.locator('input[type="password"]')).toHaveValue('')
    }
    await expect(save).toBeDisabled()
    await add('本地供应商')
    const key = dialog.locator('input[type="password"]')
    await key.fill(testKey)
    await expect(dialog.getByText('待保存', { exact: true })).toBeVisible()
    await commit()
    await expect(key).toHaveValue('')
    await expect(dialog.getByText('密钥已保存', { exact: true })).toBeVisible()
    await expect(dialog.getByText(`${endpoint}/chat/completions`, { exact: true })).toBeVisible()
    await dialog.getByRole('button', { name: '检测', exact: true }).click()
    await expect(page.getByText('模型列表接口可访问', { exact: true })).toBeVisible()
    await expect(dialog.getByText('暂无模型', { exact: true })).toBeVisible()
    await dialog.getByRole('button', { name: '获取模型列表' }).click()
    await dialog.getByRole('button', { name: '默认模型：catalog-vision' }).click()
    await dialog.getByRole('button', { name: '配置 catalog-vision' }).click()
    await dialog.getByRole('switch', { name: '视觉输入' }).click()
    await dialog.getByRole('switch', { name: '推理强度可调' }).click()
    await dialog.getByRole('button', { name: '配置 catalog-text' }).click()
    await dialog.getByRole('switch', { name: '推理强度可调' }).click()
    await dialog.getByRole('switch', { name: '用于 Agentic' }).click()
    await commit()

    await add('备用供应商')
    await expect(dialog.getByRole('button', { name: '默认模型：catalog-vision' })).toHaveCount(0)
    await dialog.getByRole('button', { name: '添加模型', exact: true }).click()
    await dialog.getByRole('textbox', { name: '模型 ID' }).fill('catalog-vision')
    await dialog.getByRole('textbox', { name: '模型 ID' }).press('Enter')
    await dialog.getByRole('switch', { name: '推理强度可调' }).click()
    await dialog.getByRole('button', { name: '添加模型', exact: true }).click()
    await dialog.getByRole('textbox', { name: '模型 ID' }).fill('manual-model')
    await dialog.getByRole('textbox', { name: '模型 ID' }).press('Enter')
    await commit()
    await dialog.getByRole('textbox', { name: '搜索供应商' }).fill('本地')
    await expect(dialog.getByRole('button', { name: /备用供应商/ })).toHaveCount(0)
    await page.reload()
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    await open()
    await expect(dialog.getByRole('button', { name: /本地供应商/ })).toHaveAttribute(
      'aria-current',
      'true',
    )
    await expect(dialog.getByRole('button', { name: '默认模型：catalog-vision' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await expect(dialog.getByRole('img', { name: '视觉输入' })).toBeVisible()
    await expect(dialog.getByText('密钥已保存', { exact: true })).toBeVisible()
    await expect(key).toHaveValue('')
    await dialog.screenshot({ path: testInfo.outputPath('model-settings.png') })
    await dialog.getByRole('button', { name: /备用供应商/ }).click()
    await dialog.getByRole('switch', { name: '用于 Agentic' }).click()
    await commit()
    await expect(providers.getByRole('button', { name: /备用供应商.*已启用/ })).toBeVisible()
    await expect(providers.getByRole('button', { name: /本地供应商.*已启用/ })).toBeVisible()
    await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    const picker = page.getByRole('button', { name: /^模型 / })
    const chooseModel = page.getByRole('button', { name: '选择模型', exact: true })
    const openModelList = async () => {
      await picker.click()
      if ((await picker.getAttribute('aria-label'))?.includes('推理强度')) await chooseModel.click()
    }
    await expect(picker).toContainText('catalog-vision')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await picker.click()
    const effort = page.getByRole('slider', { name: '推理强度' })
    const particles = page.locator('.composer-effort-particles')
    const particleRate = () => particles.evaluate(layer => layer.getAnimations()[0]?.playbackRate)
    const trailLength = () => particles.evaluate(layer =>
      parseFloat(getComputedStyle(layer, '::before').getPropertyValue('--trail-length')))
    await expect(effort).toHaveAttribute('aria-valuetext', '默认')
    await expect.poll(particleRate).toBeGreaterThan(0)
    await effort.press('ArrowRight')
    await expect.poll(particleRate).toBe(0)
    expect(await trailLength()).toBe(0)
    await effort.press('ArrowRight')
    await expect.poll(particleRate).toBeGreaterThan(0)
    const lowRate = await particleRate()
    const lowTrail = await trailLength()
    expect(lowTrail).toBeGreaterThan(0)
    await effort.press('ArrowRight')
    await expect.poll(particleRate).toBeGreaterThan(lowRate)
    const mediumRate = await particleRate()
    const mediumTrail = await trailLength()
    expect(mediumTrail).toBeGreaterThan(lowTrail)
    await effort.press('End')
    await expect.poll(particleRate).toBeGreaterThan(mediumRate)
    expect(await trailLength()).toBeGreaterThan(mediumTrail)
    await expect(picker).toHaveAccessibleName(/推理强度 高/)
    const rail = (await effort.boundingBox())!
    const railY = rail.y + rail.height / 2
    await page.mouse.move(rail.x + rail.width - 12, railY)
    await page.mouse.down()
    await page.mouse.move(rail.x + rail.width - 26, railY, { steps: 5 })
    await expect.poll(async () => Number(await effort.inputValue())).toBeLessThan(4)
    await expect.poll(async () => Number(await effort.inputValue())).toBeGreaterThan(3.5)
    await expect(effort).toHaveAttribute('aria-valuetext', '高')
    await page.mouse.move(rail.x + rail.width * 0.45, railY, { steps: 8 })
    await expect(effort).toHaveAttribute('aria-valuetext', '低')
    await expect.poll(particleRate).toBe(lowRate)
    expect(await trailLength()).toBe(lowTrail)
    await page.mouse.up()
    await expect(effort).toHaveValue('2')
    await effort.press('End')
    await expect(page.locator('.model-picker-strength-value')).toHaveText('高')
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect(particles).toHaveCSS('animation-play-state', 'paused')
    expect(await particles.evaluate(layer => getComputedStyle(layer, '::before').content)).toBe('none')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await expect(particles).toHaveCSS('animation-play-state', 'running')
    await expect.poll(particleRate).toBeGreaterThan(mediumRate)
    await page.screenshot({ path: testInfo.outputPath('composer-effort.png'), animations: 'disabled' })
    await chooseModel.click()
    const localGroup = page.getByRole('group', { name: '本地供应商' })
    const backupGroup = page.getByRole('group', { name: '备用供应商' })
    await expect(localGroup.getByRole('option', { name: 'catalog-vision', selected: true })).toBeVisible()
    await expect(backupGroup.getByRole('option', { name: 'manual-model' })).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('composer-models.png'), animations: 'disabled' })
    await backupGroup.getByRole('option', { name: 'catalog-vision' }).click()
    await expect(effort).toHaveAttribute('aria-valuetext', '默认')
    await effort.press('ArrowRight')
    await expect(picker).toHaveAccessibleName(/推理强度 关闭/)
    await chooseModel.click()
    await localGroup.getByRole('option', { name: 'catalog-vision' }).click()
    await expect(effort).toHaveAttribute('aria-valuetext', '高')
    await chooseModel.click()
    await localGroup.getByRole('option', { name: 'catalog-text' }).click()
    await expect(effort).toHaveAttribute('aria-valuetext', '默认')
    await effort.press('End')
    await effort.press('ArrowLeft')
    await expect(picker).toHaveAccessibleName(/catalog-text.*推理强度 中/)
    await page.keyboard.press('Escape')

    // The personal assistant can pick a model before its first run. Project chats have their own choices.
    const workspace = join(directory, '模型选择工作区')
    await mkdir(workspace)
    const connection = await page.evaluate(() => window.yzpt.backend())
    await app.evaluate(({ dialog }, selected) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [selected] })
    }, workspace)
    await page.evaluate(() => window.yzpt.dialogs.open('directory'))
    const created = await fetch(`${connection.baseUrl}/api/v1/workspace/create`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: workspace, name: '模型选择检查', code: 'MODELS', region_code: '320682' }),
    })
    expect(created.ok, await created.text()).toBe(true)
    await page.reload()
    const newConversation = page.locator('.primary-nav .new')
    await newConversation.click()
    await expect(picker).toHaveAccessibleName(/catalog-vision.*推理强度 高/)
    await openModelList()
    await localGroup.getByRole('option', { name: 'catalog-text' }).click()
    await expect(picker).toHaveAccessibleName(/catalog-text.*推理强度 中/)
    await page.keyboard.press('Escape')
    const send = async (conversation: string) => {
      await page.getByRole('textbox', { name: '任务目标' }).fill(`核对本轮模型 ${conversation}`)
      await page.getByRole('button', { name: '发送', exact: true }).click()
    }
    const submitted = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith('/api/v1/agent/runs'))
    await send('A')
    expect((await submitted).postDataJSON().reasoning_effort).toBe('medium')
    await expect.poll(() => calls.at(0)).toEqual({ model: 'catalog-text', authorized: true })
    const context = page.getByRole('button', { name: '上下文窗口', exact: true })
    await context.hover()
    const contextDetails = page.getByRole('tooltip', { name: /约 .*% 已用.*已用 .*标记/ })
    await expect(contextDetails).toBeAttached()
    await expect(page.locator('.composer-context-tooltip')).toBeInViewport()
    await page.screenshot({ path: testInfo.outputPath('composer-context.png'), animations: 'disabled' })
    await page.keyboard.press('Escape')
    await expect(contextDetails).toHaveCount(0)
    const rows = page.locator('.agentic-sidebar .entry-open')
    await expect(rows).toHaveCount(1)
    const aId = await rows.first().getAttribute('data-row')
    const a = rows.and(page.locator(`[data-row="${aId}"]`))
    const b = rows.and(page.locator(`[data-row]:not([data-row="${aId}"])`))
    await expect(a.locator('.entry-dot')).toHaveAttribute('data-active', 'true')
    await newConversation.click()
    await expect(picker).toContainText('catalog-vision')
    await openModelList()
    const backupModel = page.getByRole('group', { name: '备用供应商' }).getByRole('option', { name: 'manual-model' })
    await page.getByRole('listbox', { name: '选择模型' }).press('End')
    await expect(backupModel).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(picker).toContainText('manual-model')
    await send('B')
    await expect
      .poll(() => calls.find((call) => call.model === 'manual-model'))
      .toEqual({ model: 'manual-model', authorized: false })
    await expect(b).toBeVisible()
    await a.click()
    await expect(picker).toContainText('catalog-text')
    await expect(a.locator('.entry-dot')).toHaveAttribute('data-active', 'true')
    finishFirstRun()
    await expect(picker).toBeEnabled()
    await b.click()
    await expect(picker).toContainText('manual-model')
    await page.reload()
    await a.click()
    await expect(picker).toContainText('catalog-text')
    await b.click()
    await expect(picker).toContainText('manual-model')
    // A selection made after the last message is durable too.
    await openModelList()
    await localGroup.getByRole('option', { name: 'catalog-vision' }).click()
    await expect(picker).toContainText('catalog-vision')
    await expect(effort).toBeInViewport()
    await expect(page.getByRole('listbox', { name: '选择模型' })).toHaveCount(0)
    await page.reload()
    await b.click()
    await expect(picker).toContainText('catalog-vision')
    await a.click()
    await expect(picker).toContainText('catalog-text')
    await b.click()
    await openModelList()
    await backupGroup.getByRole('option', { name: 'manual-model' }).click()
    await expect(picker).toContainText('manual-model')
    await open()
    await providers.getByRole('button', { name: /备用供应商/ }).click()
    await dialog.getByRole('switch', { name: '启用 manual-model' }).click()
    await commit()
    await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    await expect(picker).toContainText('catalog-vision')
    await openModelList()
    await expect(page.getByRole('option', { name: /manual-model/ })).toHaveCount(0)
    await page.keyboard.press('Escape')
    expect(errors).toEqual([])

    await app.close()
    app = await launch()
    page = await workbenchWindow(app)
    const restoredPicker = page.getByRole('button', { name: /^模型 / })
    await page.locator('.primary-nav .new').click()
    await expect(restoredPicker).toHaveAccessibleName(/catalog-vision.*推理强度 高/)
    await restoredPicker.click()
    await page.getByRole('button', { name: '选择模型', exact: true }).click()
    await page.getByRole('group', { name: '备用供应商' }).getByRole('option', { name: 'catalog-vision' }).click()
    const restoredEffort = page.getByRole('slider', { name: '推理强度' })
    await expect(restoredEffort).toHaveAttribute('aria-valuetext', '关闭')
    await restoredEffort.press('Home')
    await page.reload()
    await restoredPicker.click()
    await page.getByRole('button', { name: '选择模型', exact: true }).click()
    await page.getByRole('group', { name: '备用供应商' }).getByRole('option', { name: 'catalog-vision' }).click()
    await expect(restoredEffort).toHaveAttribute('aria-valuetext', '默认')
  } finally {
    finishFirstRun()
    try {
      const { baseUrl, token } = await page.evaluate(() => window.yzpt.backend())
      const response = await fetch(`${baseUrl}/api/v1/agent/profiles`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ profiles: [] }),
      })
      expect(response.ok).toBe(true)
    } finally {
      await app.close()
      await new Promise<void>((done) => catalog.close(() => done()))
      await rm(directory, { recursive: true, force: true })
    }
  }
})
