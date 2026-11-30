import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, copyFile, mkdir, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const sourceSettings = process.env.YZPT_PHENOTYPE_SETTINGS

test('real phenotype evidence remains shared between Classic and Agentic', async () => {
  test.skip(
    !sourceSettings,
    'Requires explicit settings for an isolated workspace with measured plots',
  )
  test.setTimeout(180000)
  const settings = await mkdtemp(join(tmpdir(), 'yzpt-phenotype-ui-'))
  await copyFile(sourceSettings!, join(settings, 'settings.json'))
  const screenshots = resolve('../../artifacts/phenotyping/ui')
  await mkdir(screenshots, { recursive: true })
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: settings,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const openDocument = async (tab: 'measure' | 'results' | 'analysis') => {
    await page.evaluate(async (tab) => {
      const { useCommands } = await import('/src/app/commands.ts' as string)
      await useCommands().execute(`phenotype.${tab}`)
    }, tab)
  }
  try {
    await expect(page.locator('.app-shell')).toBeVisible()
    await expect(page.locator('.startup')).toHaveCount(0)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().experiments.length
        }),
      )
      .toBeGreaterThan(0)
    await page.evaluate(async () => {
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const store = useWorkbench()
      await store.selectExperiment(store.experiments[0].id)
      await store.switchObservation(store.experimentObservations[0].id)
    })
    await openDocument('measure')
    const document = page.locator('.phenotype-document:visible')
    await expect(document.getByRole('tab', { name: '参数解析', exact: true })).toBeVisible()
    await expect(document.getByText('ExG 植被阈值', { exact: true })).toBeVisible()
    await expect(document.locator('.ph-algorithm')).not.toHaveCount(0)
    await document.screenshot({ path: join(screenshots, 'classic-measure.png') })
    await document.getByRole('tab', { name: /^测量结果/ }).click()
    await expect(document.locator('.ph-table tbody tr').first()).toBeVisible()
    await expect(document.locator('.ph-table tbody tr').first()).not.toContainText('NaN')
    const measurementCount = await page.evaluate(async () => {
      const { usePhenotyping } = await import('/src/phenotyping/data.ts' as string)
      return usePhenotyping().measurements.length
    })
    expect(measurementCount).toBeGreaterThan(0)
    await document.screenshot({ path: join(screenshots, 'classic-measurements.png') })
    await document.locator('.ph-plot-link').first().click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().selectedIds.length
        }),
      )
      .toBe(1)
    await openDocument('analysis')
    await expect(document.locator('.ph-heat-cell').first()).toBeVisible()
    await document.screenshot({ path: join(screenshots, 'classic-correlation.png') })
    await document
      .locator('.ph-analysis-menu')
      .getByRole('button', { name: '回归', exact: true })
      .click()
    await expect(document.locator('.ph-scatter-dot').first()).toBeVisible()
    await expect(document.getByText('样本内拟合', { exact: true })).toBeVisible()
    const png = join(settings, 'regression-export.png')
    await app.evaluate(({ session }, path) => {
      session.defaultSession.on('will-download', (_, item) => item.setSavePath(path))
    }, png)
    await document.getByRole('button', { name: '导出 PNG', exact: true }).click()
    await expect
      .poll(async () => {
        try {
          return (await readFile(png)).subarray(0, 8).toString('hex')
        } catch {
          return ''
        }
      })
      .toBe('89504e470d0a1a0a')
    await copyFile(png, join(screenshots, 'regression-export.png'))
    await document
      .locator('.ph-analysis-menu')
      .getByRole('button', { name: '生长趋势', exact: true })
      .click()
    await expect(document.locator('.ph-chart circle').first()).toBeVisible()
    await document
      .locator('.ph-analysis-menu')
      .getByRole('button', { name: '区间筛选', exact: true })
      .click()
    await expect(document.locator('.ph-result-heading')).toBeVisible()
    await expect(document.locator('.ph-stat').first()).toContainText('入选小区')
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await openDocument('results')
    await expect(document.locator('.ph-table tbody tr').first()).toBeVisible()
    expect(
      await page.evaluate(async () => {
        const { usePhenotyping } = await import('/src/phenotyping/data.ts' as string)
        return usePhenotyping().measurements.length
      }),
    ).toBe(measurementCount)
    await page.evaluate(async () => {
      const { usePhenotyping } = await import('/src/phenotyping/data.ts' as string)
      const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
      const { usePhenotypeView } = await import('/src/phenotyping/state.ts' as string)
      const store = useWorkbench(),
        data = usePhenotyping()
      const rows = data.measurements.filter(
        (row: { trait: string; observation_id: string }) =>
          row.trait === 'coverage' && row.observation_id === store.observationId,
      )
      usePhenotypeView().thematic = {
        observationId: store.observationId,
        trait: 'coverage',
        label: rows[0].trait_label,
        unit: rows[0].unit,
        values: Object.fromEntries(
          rows.map((row: { plot_id: string; value: number | null }) => [row.plot_id, row.value]),
        ),
      }
      store.vectorStyle.mode = 'graduated'
      store.vectorStyle.field = '__measurement'
    })
    await document.locator('.ph-plot-link').first().click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await expect(page.locator('.map-legend:visible')).toContainText('覆盖')
    await page.screenshot({ path: join(screenshots, 'agentic-measurement-map.png') })
    await openDocument('analysis')
    await document
      .locator('.ph-analysis-menu')
      .getByRole('button', { name: '相关性', exact: true })
      .click()
    await expect(document.locator('.ph-heat-cell').first()).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'agentic-correlation.png') })
    await expect(page.locator('.el-message--error')).toHaveCount(0)
    expect(errors).toEqual([])
  } catch (error) {
    await page.screenshot({ path: join(screenshots, 'failure.png') })
    throw error
  } finally {
    await app.close()
  }
})
