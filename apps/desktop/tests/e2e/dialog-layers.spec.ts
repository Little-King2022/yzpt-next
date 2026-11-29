import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('nested dialogs, menus and notifications follow the shared layer order', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-dialog-layers-'))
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
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      useWorkbench().dialog = 'project'
    })
    const project = page
      .locator('.el-overlay')
      .filter({ has: page.locator('.app-dialog'), visible: true })
    await expect(project).toBeVisible()
    await page.keyboard.press('ControlOrMeta+,')
    const settings = page.locator('.settings-dialog')
    await expect(settings).toBeVisible()
    const zIndex = (element: Element) => Number(getComputedStyle(element).zIndex)
    expect(await settings.evaluate(zIndex)).toBeGreaterThan(await project.evaluate(zIndex))

    await settings.getByRole('tab', { name: '记忆', exact: true }).click()
    await settings.getByRole('button', { name: '添加记忆', exact: true }).click()
    const memory = page.getByRole('dialog', { name: '添加记忆', exact: true })
    expect(await memory.evaluate(zIndex)).toBeGreaterThan(await settings.evaluate(zIndex))
    await memory.getByRole('textbox', { name: '记忆', exact: true }).fill('Layer test')
    await memory.getByRole('combobox', { name: '类型', exact: true }).click()
    const menu = page.getByRole('listbox').filter({ visible: true }).filter({ has: page.getByRole('option') })
    await expect(menu.getByRole('option').first()).toBeVisible()
    await menu.getByRole('option').first().click()

    const memoryLayer = await memory.evaluate(zIndex)
    await page.evaluate(async () => {
      const { confirmAction } = await import('/src/app/confirm.ts' as string)
      const { showErrorToast } = await import('/src/ui/errorToast.ts' as string)
      void confirmAction('Layer test confirmation').catch(() => {})
      showErrorToast('Layer test notification')
    })
    const confirmation = page.getByRole('alertdialog', { name: 'Layer test confirmation' })
    const toast = page.locator('.el-message--error')
    expect(await confirmation.evaluate(zIndex)).toBeGreaterThan(memoryLayer)
    expect(await toast.evaluate(zIndex)).toBeGreaterThan(await confirmation.evaluate(zIndex))
    await toast.locator('.el-message__closeBtn').click()
    await page.keyboard.press('Escape')
    await expect(confirmation).toHaveCount(0)
    await expect(memory).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(memory).toHaveCount(0)
    await expect(settings).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(settings).toHaveCount(0)
    await expect(project).toBeVisible()
    await project.getByRole('button', { name: '取消', exact: true }).click()
    await expect(project).toHaveCount(0)
  } finally {
    await app.close()
    await rm(directory, { recursive: true, force: true })
  }
})
