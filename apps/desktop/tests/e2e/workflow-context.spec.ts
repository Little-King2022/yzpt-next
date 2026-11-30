import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { execFileSync } from 'node:child_process'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

test('table requests stay with their dataset and metadata drafts survive external changes', async () => {
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-workflow-context-'))
  const fixture = JSON.parse(
    execFileSync(
      resolve(process.platform === 'win32' ? '../../backend/.venv/Scripts/python.exe' : '../../backend/.venv/bin/python'),
      [
        resolve('../../backend/tests/create_presentation_fixture.py'),
        directory,
        '--workflow-context',
      ],
      {
        env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: resolve('../../backend') },
        encoding: 'utf8',
      },
    ),
  ) as { settings: string; observations: { id: string; table: string }[] }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: fixture.settings,
    },
  })
  const page = await workbenchWindow(app)
  const observations = page.locator('.explorer .observation-row')
  const grid = page.locator('.grid-document:visible')
  const form = page.locator('.inspector-panel:visible')
  const remark = form.getByRole('textbox', { name: '备注', exact: true })
  let releaseA!: () => void
  const holdA = new Promise<void>((resolveHold) => {
    releaseA = resolveHold
  })
  try {
    await expect(page.locator('.agentic-workspace')).toBeVisible()
    await expect(page.locator('.startup')).toHaveCount(0)
    const classic = page.getByRole('button', { name: 'Classic', exact: true })
    await classic.press('Enter')
    await expect(classic).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('.explorer')).toBeVisible()
    await expect(observations).toHaveCount(2)
    const credentials = await page.evaluate(() => window.yzpt.backend())
    const rest = async (path: string, method = 'GET', body?: unknown) => {
      const response = await fetch(credentials.baseUrl + '/api/v1' + path, {
        method,
        headers: {
          Authorization: `Bearer ${credentials.token}`,
          'Content-Type': 'application/json',
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      })
      const result = await response.json()
      expect(response.ok, JSON.stringify(result)).toBe(true)
      return result
    }
    const [first, second] = fixture.observations
    const aRows = `**/api/v1/datasets/${first.table}/rows?*`
    await page.route(aRows, async (route) => {
      await holdA
      await route.continue()
    })
    await observations.nth(0).click()
    const aRequest = page.waitForRequest(aRows)
    await page.locator('.layer-name').filter({ hasText: '甲期设计表' }).click()
    await aRequest
    await expect(grid.locator('.grid-toolbar strong')).toContainText('甲期设计表')
    await observations.nth(1).click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await page.locator('.layer-name').filter({ hasText: '乙期设计表' }).click()
    await expect(grid.locator('.grid-toolbar strong')).toContainText('乙期设计表')
    await expect(grid.getByText('乙期材料', { exact: true })).toBeVisible()
    const aResponse = page.waitForResponse(aRows)
    releaseA()
    await aResponse
    await expect(grid.getByText('甲期材料', { exact: true })).toHaveCount(0)
    await expect(grid.getByText('乙期材料', { exact: true })).toBeVisible()

    await observations.nth(0).click()
    await remark.fill('未保存的田间备注')
    const records = await rest('/observations')
    const a = records.find((record: { id: string }) => record.id === first.id)
    await rest(`/observations/${first.id}`, 'PUT', {
      experiment_id: a.parent_id,
      name: a.name,
      code: a.code,
      observed_at: a.data.observed_at,
      sensor_profile_id: a.data.sensor_profile_id,
      location: a.data.location,
      flight: a.data.flight,
      params_override: a.data.params_override,
      remark: '外部修改',
    })
    await expect(form.getByText('记录已更新，草稿已保留')).toBeVisible()
    await expect(remark).toHaveValue('未保存的田间备注')
    await observations.nth(1).click()
    await expect(remark).not.toHaveValue('未保存的田间备注')
    await page.reload()
    await expect(observations).toHaveCount(2)
    await observations.nth(0).click()
    await expect(remark).toHaveValue('未保存的田间备注')
    await expect(form.getByRole('button', { name: '保存', exact: true })).toBeDisabled()
    await form.getByRole('button', { name: '重置', exact: true }).click()
    await expect(remark).toHaveValue('外部修改')

    const runCount = (await rest('/agent/runs')).length
    await page.getByRole('button', { name: 'Agentic', exact: true }).press('Enter')
    // Send the same typed link as an OpenUI button and assert the visible shared workbench.
    await page.evaluate(
      async ({ id }) => {
        const { useAgentic } = await import('/src/agentic/workspace.ts' as string)
        useAgentic().openEntity('dataset', id)
      },
      { id: second.table },
    )
    await expect(grid.locator('.grid-toolbar strong')).toContainText('乙期设计表')
    await expect(grid.getByText('乙期材料', { exact: true })).toBeVisible()
    expect((await rest('/agent/runs')).length).toBe(runCount)
  } catch (error) {
    await page.screenshot({ path: test.info().outputPath('workflow-context-failure.png') })
    throw error
  } finally {
    releaseA()
    await app.close()
  }
})
