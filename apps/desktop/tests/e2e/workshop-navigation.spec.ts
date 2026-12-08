import { test, expect, _electron as electron } from '@playwright/test'
import { mkdir, mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { workbenchWindow } from './workbench-window'

test('workshop navigation preserves drafts and shows scoped attachments beside the CV chat', async () => {
  test.setTimeout(120000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-workshop-navigation-'))
  const workspace = join(directory, '中文 工作区')
  const examples = join(directory, 'no-examples')
  await mkdir(workspace)
  await mkdir(examples)
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: join(directory, 'settings'),
      YZPT_CV_EXAMPLES: examples,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home')).toBeVisible()
    const connection = await page.evaluate(() => window.yzpt.backend())
    const request = async (path: string, method: string, body: object) => {
      const response = await fetch(connection.baseUrl + path, {
        method, headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      expect(response.ok, await response.text()).toBe(true)
    }
    await app.evaluate(({ dialog }, selected) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [selected] })
    }, workspace)
    await page.evaluate(() => window.yzpt.dialogs.open('directory'))
    await request('/api/v1/workspace/create', 'POST', {
      path: workspace, name: '工坊导航检查', code: 'NAV', region_code: '320682',
    })
    await request('/api/v1/cv/tasks', 'POST', {
      name: '小麦模型导航检查', task_type: 'object_detection', classes: ['麦穗'],
    })
    await page.evaluate(() => localStorage.setItem('yzpt.agentic.layout.v1', JSON.stringify({
      sidebar: 325, panel: 1600, sidebarCollapsed: false, panelOpen: true, tab: 'map',
    })))
    await page.reload()
    await expect(page.locator('.agentic-workspace:not(.home)')).toBeVisible()
    const navigation = page.locator('.primary-nav')
    for (const label of ['地图', '概览', '作业', '表型分析'])
      await expect(navigation.getByRole('button', { name: label, exact: true })).toHaveCount(0)
    await expect(navigation.locator('[data-testid="nav-personal-bot"]')).toBeVisible()
    await expect(navigation.locator('.bot-avatar')).toBeVisible()
    await expect(page.locator('.statusbar .pet-button')).toHaveCount(0)
    const historyTitle = page.locator('.project-history-label')
    await expect(historyTitle).toHaveCSS('white-space', 'nowrap')
    await page.getByRole('button', { name: '项目对话 · 更多', exact: true }).click()
    await expect(page.getByRole('menuitem', { name: '新建文件夹', exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(navigation.locator('.new')).toBeVisible()
    await expect(navigation.getByRole('button', { name: '工具库', exact: true })).toBeVisible()
    await page.locator('[data-nav="modelops"]').click()
    const workshop = page.locator('.modelops-page')
    const chat = workshop.locator('.cv-agent-main')
    const composer = chat.locator('textarea').first()
    await expect(composer).toBeVisible()
    await expect(page.locator('.statusbar .pet-button')).toHaveCount(0)
    await expect(composer).toBeEnabled()
    await composer.fill('保留这份尚未发送的工坊草稿')
    await expect(chat.getByRole('button', { name: '发送', exact: true })).toBeDisabled()
    await expect(chat.locator('.model-chip')).toBeVisible()
    await expect.poll(async () => (await chat.boundingBox())!.width).toBeGreaterThanOrEqual(420)

    // This is a registered local text fixture, not a model response or fabricated scientific result.
    const attachmentText = Array.from({ length: 80 }, (_, index) => `Workshop attachment line ${index + 1}`).join('\n')
    await page.evaluate(async (text) => {
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      await useAgent().attachBlob('工坊附件.txt', new Blob([text], { type: 'text/plain' }))
    }, attachmentText)
    await chat.locator('.attachment-open').click()
    await expect(page.locator('.context-panel')).toBeVisible()
    await expect(page.locator('.context-panel .preview-text')).toHaveText(attachmentText)
    const preview = page.locator('.context-panel .panel-view:visible')
    await preview.hover()
    await page.mouse.wheel(0, 300)
    await expect.poll(() => preview.evaluate(element => element.scrollTop)).toBeGreaterThan(0)
    await preview.focus()
    await page.keyboard.press('ControlOrMeta+Home')
    await expect.poll(() => preview.evaluate(element => element.scrollTop)).toBe(0)
    await page.keyboard.press('PageDown')
    await expect.poll(() => preview.evaluate(element => element.scrollTop)).toBeGreaterThan(0)
    await expect(chat).toBeVisible()
    await expect(composer).toHaveValue('保留这份尚未发送的工坊草稿')
    await expect(workshop.locator('.workspace-dock')).toBeHidden()
    await page.locator('.context-panel').getByRole('button', { name: '关闭面板', exact: true }).click()
    await expect(workshop.locator('.workspace-dock')).toBeVisible()

    // Shared documents remain available through the existing context panel.
    await navigation.locator('[data-nav="modelops"]').click()
    await expect(workshop).toHaveCount(0)
    await page.locator('.agentic-center').getByRole('button', { name: '打开面板', exact: true }).click()
    const context = page.locator('.context-panel')
    await context.getByRole('tab', { name: '地图', exact: true }).click()
    await expect(context.locator('.map-document')).toBeVisible()
    await expect.poll(() => context.evaluate((element) =>
      element.getBoundingClientRect().right <= document.documentElement.clientWidth + 1,
    )).toBe(true)
    for (const name of ['最大化', '关闭面板']) {
      const control = context.getByRole('button', { name, exact: true })
      await expect(control).toBeVisible()
      expect(await control.evaluate((element) =>
        element.getBoundingClientRect().right <= window.innerWidth,
      )).toBe(true)
    }
    await expect(context.locator('.map-controls')).toBeVisible()
    expect(await context.locator('.map-controls').evaluate((element) =>
      element.getBoundingClientRect().right <= window.innerWidth,
    )).toBe(true)
    expect(await page.locator('.agentic-center').evaluate(element => element.clientWidth)).toBeGreaterThanOrEqual(360)
    expect(await page.evaluate(() => JSON.parse(localStorage.getItem('yzpt.agentic.layout.v1')!).panel)).toBe(1600)
    await navigation.locator('[data-nav="modelops"]').click()
    await expect(workshop).toBeVisible()
    await expect(composer).toHaveValue('保留这份尚未发送的工坊草稿')
  } finally {
    await app.close()
  }
})
