import { expect, test, _electron as electron } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { workbenchWindow } from './workbench-window'

test('Classic runs calibrated radiometry, atmosphere and both manual and automatic alignment across observations', async () => {
  test.setTimeout(270_000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-corrections-'))
  const fixture = JSON.parse(
    execFileSync(
      resolve(
        process.platform === 'win32'
          ? '../../backend/.venv/Scripts/python.exe'
          : '../../backend/.venv/bin/python',
      ),
      [resolve('../../backend/tests/create_presentation_fixture.py'), directory, '--corrections'],
      {
        env: { ...process.env, PYTHONPATH: resolve('../../backend'), PYTHONUTF8: '1' },
        encoding: 'utf8',
      },
    ),
  ) as {
    settings: string
    observations: { id: string; rgb: string; date: string }[]
  }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      YZPT_USER_DATA: fixture.settings,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
    },
  })
  const page = await workbenchWindow(app)
  try {
    await expect(page.locator('.agentic-workspace')).toBeVisible({ timeout: 30000 })
    await expect(page.locator('.startup')).toHaveCount(0)
    await page.getByRole('button', { name: 'Classic', exact: true }).press('Enter')
    await page.locator('.explorer .observation-row').first().click()
    await page.getByRole('tab', { name: '数据处理', exact: true }).click()
    const tool = page.locator('.tool-window')
    const connection = await page.evaluate(() => window.yzpt.backend())
    async function rest(path: string) {
      const response = await fetch(connection.baseUrl + '/api/v1' + path, {
        headers: { Authorization: 'Bearer ' + connection.token },
      })
      expect(response.ok, path).toBeTruthy()
      return response.json()
    }
    async function open(label: string) {
      await page.locator('.ribbon-body').getByRole('button', { name: label, exact: true }).click()
      await expect(tool).toHaveAttribute('aria-label', label)
    }
    async function choose(field: string, option: string | RegExp) {
      await tool.getByRole('combobox', { name: field, exact: true }).click()
      await page.getByRole('option', { name: option, exact: typeof option === 'string' }).click()
    }
    async function run(name: string) {
      await tool.getByRole('textbox', { name: '成果名称' }).fill(name)
      const execute = tool.getByRole('button', { name: '执行', exact: true })
      await expect(execute).toBeEnabled()
      const [response] = await Promise.all([
        page.waitForResponse(
          (r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST',
        ),
        execute.click(),
      ])
      const job = await response.json()
      expect(response.ok(), JSON.stringify(job)).toBeTruthy()
      await expect(tool).toHaveCount(0)
      const readJob = async () =>
        (await rest('/jobs')).find((item: { id: string }) => item.id === job.id)
      await expect
        .poll(
          async () => {
            const r = await readJob()
            return r.state === 'failed' ? r.message : r.state
          },
          { timeout: 40000 },
        )
        .toBe('succeeded')
      const completed = await readJob()
      const rows = await rest('/datasets?observation_id=' + fixture.observations[0].id)
      const dataset = rows.find((r: { id: string }) => r.id === completed.result.dataset_ids[0])
      expect(dataset.name).toBe(name)
      await expect(
        page
          .locator('.explorer .layer-name')
          .getByText(name, { exact: true })
          .or(page.locator('.explorer .layer-name').filter({ hasText: name }))
          .first(),
      ).toBeVisible()
      return dataset
    }
    await open('辐射校正')
    const chooseSource = async (name: RegExp) => {
      await tool.locator('.dataset-picker').getByRole('button', { name }).click()
    }
    await chooseSource(/2025-03-20-dsm/)
    await expect(tool.getByRole('alert')).toContainText('不匹配')
    await expect(tool.getByRole('button', { name: '执行', exact: true })).toBeDisabled()
    await chooseSource(/2025-03-20-rgb/)
    await choose('输出物理量', '大气顶反射率（太阳高度角已校正）')
    await expect(tool.locator('.data-table tbody tr')).toHaveCount(3)
    for (const row of await tool.locator('.data-table tbody tr').all()) {
      await row.getByRole('spinbutton').nth(0).fill('0.003')
      await row.getByRole('spinbutton').nth(1).fill('0')
    }
    const toa = await run('反射率定标')
    expect(toa.data.meta.physical_quantity).toBe('toa_reflectance')
    expect(toa.data.meta.provenance.diagnostics.bands).toHaveLength(3)
    await open('大气校正')
    await tool.getByRole('button', { name: /反射率定标/ }).click()
    await expect(tool.getByRole('combobox', { name: '输入物理量' })).toContainText('大气顶反射率')
    const surface = await run('暗目标校正')
    expect(surface.data.meta.provenance.inputs).toEqual([toa.id])
    expect(surface.data.meta.provenance.diagnostics.bands[0].path_reflectance).toEqual(
      expect.any(Number),
    )
    await open('辐射校正')
    await choose('输出物理量', '入瞳辐亮度（W·m⁻²·sr⁻¹·μm⁻¹）')
    const radiance = await run('辐亮度定标')
    await open('大气校正')
    await tool.getByRole('button', { name: /辐亮度定标/ }).click()
    await expect(tool.getByRole('combobox', { name: '校正方式' })).toContainText('6S')
    for (const row of await tool.locator('.data-table tbody tr').all()) {
      await row.getByRole('spinbutton').nth(0).fill('0.9')
      await row.getByRole('spinbutton').nth(1).fill('0.01')
      await row.getByRole('spinbutton').nth(2).fill('0.1')
    }
    const sixs = await run('6S 系数校正')
    expect(sixs.data.meta.provenance.inputs).toEqual([radiance.id])
    expect(sixs.data.meta.provenance.diagnostics.bands[0].xa).toBe(0.9)
    await page.locator('.explorer .layer-name').filter({ hasText: '6S 系数校正' }).click()
    const bandDetails = page.locator('.correction-quality details').first()
    await bandDetails.locator('summary').click()
    await expect(bandDetails.locator('dt').filter({ hasText: /^xa$/ })).toBeVisible()
    await expect(bandDetails.locator('dt').filter({ hasText: /^xb$/ })).toBeVisible()
    await expect(bandDetails.locator('dt').filter({ hasText: /^xc$/ })).toBeVisible()
    await open('辐射校正')
    await choose('校正方式', '标定板经验线')
    for (const [p, panel] of (await tool.locator('.calibration-panel').all()).entries()) {
      const rows = panel.locator('tbody tr')
      await expect(rows).toHaveCount(3)
      for (const row of await rows.all()) {
        await row
          .getByRole('spinbutton')
          .nth(0)
          .fill(p ? '200' : '10')
        await row
          .getByRole('spinbutton')
          .nth(1)
          .fill(p ? '0.8' : '0.1')
      }
    }
    const empirical = await run('标定板结果')
    expect(empirical.data.meta.provenance.diagnostics.bands[0].fit_rmse).toBeLessThan(1e-6)
    await open('几何校正')
    await chooseSource(/2025-03-20-rgb/)
    await tool.getByRole('button', { name: '添加', exact: true }).click()
    await tool.getByRole('button', { name: '撤销', exact: true }).click()
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(0)
    await tool.getByRole('button', { name: '重做', exact: true }).click()
    await tool.getByRole('button', { name: '从地图取点' }).click()
    await tool.locator('.pick-canvas').click()
    await expect(tool.getByRole('spinbutton', { name: '源 X 1' })).not.toHaveValue('')
    const csv =
      'id,src_x,src_y,dst_x,dst_y\nNW,500001,3299999,500002,3299998\nNE,500048,3299999,500049,3299998\nSW,500001,3299952,500002,3299951\nSE,500048,3299952,500049,3299951'
    const importPoints = () =>
      tool
        .locator('input[type=file]')
        .setInputFiles({ name: '控制点.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })
    await importPoints()
    await tool.getByRole('button', { name: '取消', exact: true }).last().click()
    await open('几何校正')
    await expect(tool.locator('.control-points tbody tr')).toHaveCount(4)
    const rectified = await run('控制点几何校正')
    expect(rectified.data.meta.provenance.diagnostics.rmse_pixels).toBeLessThan(0.001)
    await open('空间配准')
    await chooseSource(/2025-03-20-rgb/)
    await choose('参考观测', /2025-04-02/)
    await choose('参考影像', /rgb/)
    await importPoints()
    await choose('取点坐标', '目标坐标')
    await tool.getByRole('button', { name: '从地图取点' }).click()
    await expect(tool.locator('.point-picker strong')).toContainText('2025-04-02')
    await tool.getByRole('button', { name: '从地图取点' }).click()
    const registered = await run('跨观测手动配准')
    expect(registered.data.meta.provenance.inputs).toEqual([
      fixture.observations[0].rgb,
      fixture.observations[1].rgb,
    ])
    await open('空间配准')
    await choose('校正方式', '影像特征自动匹配')
    const automatic = await run('跨观测自动配准')
    expect(automatic.data.meta.provenance.diagnostics.method).toBe('automatic')
    expect(automatic.data.meta.provenance.diagnostics.rmse_pixels).toBeLessThan(2)
    await page.locator('.explorer .layer-name').filter({ hasText: '跨观测自动配准' }).click()
    await expect(page.locator('.correction-quality')).toContainText('拟合 RMSE')
  } catch (error) {
    await test.info().attach('classic-screen', {
      body: await page.locator('body').ariaSnapshot(),
      contentType: 'text/plain',
    })
    throw error
  } finally {
    await app.close()
  }
})
