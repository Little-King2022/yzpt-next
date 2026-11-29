import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { serveRecommendations } from './recommendationFixture'
import { once } from 'node:events'
import { mkdtemp, rm } from 'node:fs/promises'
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
    await nameField.press('Enter')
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
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
    },
  })
  const page = await workbenchWindow(app)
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
    await dialog.getByRole('switch', { name: '用于 Agentic' }).click()
    await commit()

    await add('备用供应商')
    await expect(dialog.getByRole('button', { name: '默认模型：catalog-vision' })).toHaveCount(0)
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
    const picker = page.getByRole('combobox', { name: '选择模型' })
    await expect(picker).toContainText('catalog-vision')
    await picker.click()
    const localGroup = page.getByRole('group', { name: '本地供应商' })
    const backupGroup = page.getByRole('group', { name: '备用供应商' })
    await expect(localGroup.getByRole('option', { name: 'catalog-vision' })).toBeVisible()
    await expect(backupGroup.getByRole('option', { name: 'manual-model' })).toBeVisible()
    await localGroup.getByRole('option', { name: 'catalog-text' }).click()
    await expect(picker).toContainText('catalog-text')
    const send = async (conversation: string) => {
      await page.getByRole('textbox', { name: '任务目标' }).fill(`核对本轮模型 ${conversation}`)
      await page.getByRole('button', { name: '发送', exact: true }).click()
    }
    await send('A')
    await expect.poll(() => calls.at(0)).toEqual({ model: 'catalog-text', authorized: true })
    const rows = page.locator('.agentic-sidebar .entry-open')
    await expect(rows).toHaveCount(1)
    const aId = await rows.first().getAttribute('data-row')
    const a = rows.and(page.locator(`[data-row="${aId}"]`))
    const b = rows.and(page.locator(`[data-row]:not([data-row="${aId}"])`))
    await expect(a.locator('.entry-dot')).toHaveAttribute('data-active', 'true')
    await page.locator('.primary-nav .new').click()
    await expect(picker).toContainText('catalog-vision')
    await picker.click()
    const backupModel = page.getByRole('group', { name: '备用供应商' }).getByRole('option', { name: 'manual-model' })
    await backupModel.focus()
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
    await picker.click()
    await localGroup.getByRole('option', { name: 'catalog-vision' }).click()
    await expect(picker).toContainText('catalog-vision')
    await page.reload()
    await b.click()
    await expect(picker).toContainText('catalog-vision')
    await a.click()
    await expect(picker).toContainText('catalog-text')
    await b.click()
    await picker.click()
    await backupGroup.getByRole('option', { name: 'manual-model' }).click()
    await expect(picker).toContainText('manual-model')
    await open()
    await providers.getByRole('button', { name: /备用供应商/ }).click()
    await dialog.getByRole('switch', { name: '启用 manual-model' }).click()
    await commit()
    await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    await expect(picker).toContainText('catalog-vision')
    await picker.click()
    await expect(page.getByRole('option', { name: /manual-model/ })).toHaveCount(0)
    await page.keyboard.press('Escape')
    expect(errors).toEqual([])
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
