import { expect, test, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('Classic extracts signed plot heights from a flight and Agentic opens the same results', async () => {
  const seed = process.env.YZPT_DEMO_SEED
  test.skip(!seed, 'Requires the local Yancheng research seed')
  test.setTimeout(180_000)
  const settings = await mkdtemp(join(tmpdir(), 'yzpt-height-ui-'))
  await writeFile(
    join(settings, 'settings.json'),
    JSON.stringify({ demo_seed_path: seed, theme: 'light' }),
  )
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      YZPT_USER_DATA: settings,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await page.getByTestId('demo-title-enter').click()
    await expect(page.getByTestId('demo-bar')).toBeVisible()
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await page.getByTestId('demo-scene-measurements').click()
    const panel = page.locator('.phenotype-document:visible')
    await panel.getByRole('tab', { name: '各期株高' }).click()
    await panel.getByRole('button', { name: '选中有 DSM 的观测' }).click()
    const dates = panel.locator('.ph-source-row')
    for (const date of ['20250320', '20250402']) {
      const row = dates.filter({
        hasText: date.slice(0, 4) + '-' + date.slice(4, 6) + '-' + date.slice(6),
      })
      await row.getByRole('combobox').first().click()
      await page.getByRole('option', { name: date, exact: true }).click()
    }
    await panel.getByRole('button', { name: '预检', exact: true }).click()
    await expect(panel.getByText('可执行', { exact: true })).toBeVisible()
    await expect(panel.getByText(/确认 DSM 的垂直单位/)).toBeVisible()
    await panel.getByRole('button', { name: '开始解析', exact: true }).click()
    await expect(panel.getByRole('button', { name: '计算批次', exact: true })).toBeVisible()
    await panel.getByRole('button', { name: '株高结果' }).click()
    await expect(panel.locator('.ph-plot-link')).toHaveCount(6, { timeout: 90_000 })
    const resultText = await panel.locator('tr:has(.ph-plot-link)').allTextContents()
    expect(resultText.every((row) => row.includes('本期 DSM 拟合') && row.includes('0.1'))).toBe(
      true,
    )
    await page
      .getByRole('group', { name: '工作模式' })
      .getByRole('button', { name: 'Agentic' })
      .click()
    const layoutSaved = page.waitForResponse(response =>
      response.url().endsWith('/api/v1/settings') && response.request().method() === 'PUT' &&
      response.ok() && !!response.request().postDataJSON()?.layout?.agent)
    await page.getByRole('button', { name: '表型分析', exact: true }).first().click()
    await panel.getByRole('tab', { name: '各期株高' }).click()
    await panel.getByRole('button', { name: '株高结果' }).click()
    await expect(panel.locator('.ph-plot-link')).toHaveCount(6)
    expect(await panel.locator('tr:has(.ph-plot-link)').allTextContents()).toEqual(resultText)
    await layoutSaved
  } finally {
    await app.close()
  }
})
