import { test, expect, _electron as electron, type Page, type TestInfo } from '@playwright/test'
import { access, cp, mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { workbenchWindow } from './workbench-window'

const seed = process.env.YZPT_DEMO_SEED || resolve('../../resources/demo/yancheng-v1')

async function launchIsolated(testInfo: TestInfo, withProject = true) {
  if (withProject) {
    const available = await access(join(seed, 'yzpt.db')).then(
      () => true,
      () => false,
    )
    test.skip(!available, 'Requires a locally prepared real demo seed')
  }
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-ux-workflows-'))
  const userData = join(directory, 'user-data')
  const workspace = join(directory, '真实数据 体验回归')
  await mkdir(userData)
  const digest = async () =>
    createHash('sha256')
      .update(await readFile(join(seed, 'yzpt.db')))
      .digest('hex')
  const sourceHash = withProject ? await digest() : undefined
  if (withProject) await cp(seed, workspace, { recursive: true })
  await writeFile(
    join(userData, 'settings.json'),
    JSON.stringify({
      theme: 'light',
      ...(withProject ? { last_workspace: workspace, recent: [workspace] } : {}),
    }),
  )
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(([name]) => !name.startsWith('YZPT_AGENT_')),
      ),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: userData,
    },
  })
  const page = await workbenchWindow(app).catch(async (error: unknown) => {
    await app.close()
    throw error
  })
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  try {
    await expect(page.locator('.startup')).toHaveCount(0)
    if (withProject) {
      await expect(page.getByRole('button', { name: 'Classic', exact: true })).toBeVisible()
      await page.getByRole('button', { name: 'Classic', exact: true }).click()
      await expect(page.locator('.ribbon')).toBeVisible()
      await expect(page.locator('.explorer .experiment-row').first()).toBeVisible()
    } else {
      await expect(page.locator('.agentic-workspace.home')).toBeVisible({ timeout: 30000 })
    }
  } catch (error) {
    await page.screenshot({ path: testInfo.outputPath('startup-failure.png') }).catch(() => {})
    await app.close()
    throw error
  }
  return {
    page,
    async close() {
      try {
        await testInfo.attach('isolated-workspace', {
          body: JSON.stringify(
            { directory, workspace: withProject ? workspace : null, sourceHash, errors },
            null,
            2,
          ),
          contentType: 'application/json',
        })
        expect(errors).toEqual([])
        if (withProject) expect(await digest()).toBe(sourceHash)
      } finally {
        await app.close()
      }
    },
  }
}

async function openModels(page: Page) {
  await page.keyboard.press('ControlOrMeta+,')
  const settings = page.locator('.settings-dialog')
  await expect(settings).toBeVisible()
  await settings.getByRole('tab', { name: '模型', exact: true }).click()
  return settings
}

test('model drafts survive setting tabs and close offers continue or discard', async ({}, testInfo) => {
  test.setTimeout(120000)
  const session = await launchIsolated(testInfo, false)
  const { page } = session
  try {
    const settings = await openModels(page)
    const draftName = '体验回归 未保存供应商'
    await settings.getByRole('button', { name: '添加供应商', exact: true }).click()
    const name = settings.getByRole('textbox', { name: '供应商名称', exact: true })
    await name.fill(draftName)
    await name.press('Enter')
    await expect(settings.getByRole('button', { name: '保存', exact: true })).toBeEnabled()

    await settings.getByRole('tab', { name: '外观', exact: true }).click()
    await expect(settings.getByRole('tabpanel')).toHaveCount(1)
    await expect(settings.getByRole('tabpanel')).toHaveAttribute('data-state', 'active')
    await expect(settings.getByRole('button', { name: '添加供应商', exact: true })).toBeHidden()
    await settings.getByRole('tab', { name: '模型', exact: true }).click()
    await expect(settings.getByRole('tabpanel')).toHaveCount(1)
    await expect(settings.locator('.provider-title h3')).toHaveText(draftName)
    await expect(settings.getByRole('button', { name: '保存', exact: true })).toBeEnabled()

    await settings.getByRole('button', { name: '关闭', exact: true }).click()
    const confirmation = page.getByRole('alertdialog', {
      name: '放弃设置中的未保存修改？',
      exact: true,
    })
    await expect(confirmation).toBeVisible()
    await confirmation.getByRole('button', { name: '继续编辑', exact: true }).click()
    await expect(confirmation).toBeHidden()
    await expect(settings.locator('.provider-title h3')).toHaveText(draftName)

    await settings.getByRole('button', { name: '关闭', exact: true }).click()
    await confirmation.getByRole('button', { name: '放弃', exact: true }).click()
    await expect(settings).toBeHidden()
    await openModels(page)
    await expect(settings.getByRole('button', { name: new RegExp(draftName) })).toHaveCount(0)
    await expect(settings.getByRole('button', { name: '保存', exact: true })).toBeDisabled()
    await settings.screenshot({ path: testInfo.outputPath('settings-draft-discarded.png') })
    await settings.getByRole('button', { name: '关闭', exact: true }).click()
    await expect(page.getByRole('alertdialog')).toHaveCount(0)
  } finally {
    await session.close()
  }
})

test('resample keeps compound-CRS inputs readable and footer reachable after dragging', async ({}, testInfo) => {
  test.setTimeout(150000)
  const session = await launchIsolated(testInfo)
  const { page } = session
  try {
    // Select an existing real observation containing a compound CRS; no raster or Job is fabricated.
    let compoundName = ''
    const observations = page.locator('.explorer .observation-row')
    await expect(observations.first()).toBeVisible()
    for (let index = 0; index < (await observations.count()); index++) {
      await observations.nth(index).click()
      await expect(observations.nth(index)).toHaveClass(/active/)
      await expect(page.locator('.map-canvas:visible')).toHaveAttribute('aria-busy', 'false')
      compoundName = await page.evaluate(async () => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        return (
          useWorkbench().datasets.find(
            (item: { data: { kind: string; crs?: string }; name: string }) =>
              item.data.kind === 'raster' && /COMPD_CS|COMPOUNDCRS/.test(item.data.crs || ''),
          )?.name || ''
        )
      })
      if (compoundName) break
    }
    expect(compoundName, 'The real seed must contain a raster with a compound CRS').not.toBe('')
    await page.route('**/api/v1/datasets/*/thumbnail', (route) => route.abort('failed'))
    const thumbnailFailure = page.waitForEvent('requestfailed', {
      predicate: (request) => request.url().includes('/thumbnail'),
    })
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '数据处理', exact: true }).click()
    await page.locator('.ribbon-body').getByRole('button', { name: '重采样', exact: true }).click()
    await thumbnailFailure
    const tool = page.getByRole('dialog', { name: '重采样', exact: true })
    const picker = tool.locator('.dataset-picker')
    const input = picker
      .locator('.dataset-option')
      .filter({ has: page.getByText(compoundName, { exact: true }) })
      .first()
    await input.click()
    await expect(input).toHaveAttribute('aria-pressed', 'true')
    await expect(input.locator('.chip')).toBeInViewport({ ratio: 1 })
    expect(await picker.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(
      true,
    )
    await expect(input.locator('small')).not.toContainText('COMPD_CS[')
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeEnabled()

    const header = await tool.locator('header').boundingBox()
    expect(header).not.toBeNull()
    const viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }))
    await page.mouse.move(header!.x + 80, header!.y + header!.height / 2)
    await page.mouse.down()
    await page.mouse.move(viewport.width - 1, viewport.height - 1, { steps: 12 })
    await page.mouse.up()
    const bounds = await tool.boundingBox()
    expect(bounds).not.toBeNull()
    expect(bounds!.x).toBeGreaterThanOrEqual(11)
    expect(bounds!.y).toBeGreaterThanOrEqual(11)
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(viewport.width - 11)
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(viewport.height - 11)
    await expect(tool.getByRole('button', { name: '运行', exact: true })).toBeInViewport({
      ratio: 1,
    })
    await expect(tool.getByRole('button', { name: '取消', exact: true })).toBeInViewport({
      ratio: 1,
    })
    await tool.screenshot({ path: testInfo.outputPath('resample-dragged.png') })
    await tool.getByRole('button', { name: '取消', exact: true }).click()
    await expect(tool).toBeHidden()
  } finally {
    await session.close()
  }
})

test('experiment codes report invalid and duplicate values before submission', async ({}, testInfo) => {
  test.setTimeout(120000)
  const session = await launchIsolated(testInfo)
  const { page } = session
  try {
    const existingCode = (
      await page.locator('.explorer .experiment-row .tree-code').first().innerText()
    ).trim()
    expect(existingCode).not.toBe('')
    const originalCount = await page.locator('.explorer .experiment-row').count()
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '开始', exact: true }).click()
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '新建实验', exact: true })
      .click()
    const dialog = page.locator('.app-dialog:visible')
    await dialog.getByRole('textbox', { name: '名称', exact: true }).fill('体验回归未提交试验')
    const code = dialog.getByRole('textbox', { name: '编码', exact: true })
    const create = dialog.getByRole('button', { name: '创建', exact: true })
    await code.fill('非法 编码')
    await expect(code).toHaveAttribute('aria-invalid', 'true')
    await expect(
      dialog.getByText('编码只能包含 1–40 位字母、数字、下划线或连字符', { exact: true }),
    ).toBeVisible()
    await expect(create).toBeDisabled()

    await code.fill(existingCode)
    await expect(code).toHaveAttribute('aria-invalid', 'true')
    await expect(dialog.getByText('此试验编码已存在', { exact: true })).toBeVisible()
    await expect(create).toBeDisabled()
    await dialog.screenshot({ path: testInfo.outputPath('experiment-duplicate-code.png') })

    await code.fill('UX_CHECK_2026')
    await expect(code).not.toHaveAttribute('aria-invalid', 'true')
    await expect(dialog.getByText('此试验编码已存在', { exact: true })).toHaveCount(0)
    await expect(create).toBeEnabled()
    await code.fill('')
    await expect(create).toBeEnabled()
    await dialog.getByRole('button', { name: '取消', exact: true }).click()
    await expect(dialog).toBeHidden()
    await expect(page.locator('.explorer .experiment-row')).toHaveCount(originalCount)
  } finally {
    await session.close()
  }
})

test('task search and status filters use real history and recover from no matches', async ({}, testInfo) => {
  test.setTimeout(120000)
  const session = await launchIsolated(testInfo)
  const { page } = session
  try {
    await page.locator('.ribbon-tabs').getByRole('tab', { name: '视图', exact: true }).click()
    await page
      .locator('.ribbon-body')
      .getByRole('button', { name: '任务中心', exact: true })
      .click()
    const tasks = page.locator('.task-center:visible')
    const rows = tasks.locator('tbody tr')
    await expect(rows.first()).toBeVisible()
    const originalCount = await rows.count()
    expect(originalCount).toBeGreaterThan(0)
    const history = await rows.evaluateAll((elements) =>
      elements.map((element) => ({
        title: element.querySelector('.task-identity strong')?.textContent?.trim() || '',
        state: element.querySelector('.task-state-col .status-tag')?.textContent?.trim() || '',
      })),
    )
    const target =
      history.find((item) => item.state === '失败') ||
      history.find((item) => item.state === '已完成')
    expect(target).toBeTruthy()
    const search = tasks.getByRole('searchbox', { name: '搜索任务', exact: true })
    await search.fill(target!.title)
    await expect(rows.first()).toBeVisible()
    await tasks.getByRole('combobox', { name: '状态', exact: true }).click()
    await page.getByRole('option', { name: target!.state, exact: true }).click()
    await expect(rows.first()).toBeVisible()
    expect(await rows.locator('.task-state-col .status-tag').allTextContents()).toEqual(
      Array(await rows.count()).fill(target!.state),
    )
    await tasks.screenshot({ path: testInfo.outputPath('tasks-filtered.png') })

    await search.fill('不存在的任务_UX_NO_MATCH_20261209')
    await expect(tasks.getByText('无匹配任务', { exact: true })).toBeVisible()
    await expect(rows).toHaveCount(0)
    await tasks
      .locator('.empty-card')
      .getByRole('button', { name: '清除筛选', exact: true })
      .click()
    await expect(search).toHaveValue('')
    await expect(tasks.getByRole('combobox', { name: '状态', exact: true })).toHaveText('全部状态')
    await expect(rows).toHaveCount(originalCount)
  } finally {
    await session.close()
  }
})
