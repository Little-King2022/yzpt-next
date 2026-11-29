import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { mkdtemp, copyFile, mkdir, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const sourceSettings = process.env.YZPT_SCIENCE_SETTINGS

test('real model classifications, pointcloud traits and raster predictions share both modes', async () => {
  test.skip(
    !sourceSettings,
    'Requires explicitly selected isolated scientific acceptance workspace',
  )
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-science-ui-'))
  await copyFile(sourceSettings!, join(directory, 'settings.json'))
  const screenshots = resolve('../../artifacts/science-extensions/ui')
  await mkdir(screenshots, { recursive: true })
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: 'http://127.0.0.1:5173',
      YZPT_USER_DATA: directory,
    },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const consoleErrors: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  async function open(tab: string, observationId: string) {
    await page.evaluate(
      async ({ tab, observationId }) => {
        const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
        const { usePhenotypeView } = await import('/src/phenotyping/state.ts' as string)
        const { useWorkbenchMode } = await import('/src/stores/mode.ts' as string)
        const { useAgentic } = await import('/src/agentic/workspace.ts' as string)
        const workbench = useWorkbench()
        if (!(await workbench.switchObservation(observationId)))
          throw new Error('Observation switch rejected')
        usePhenotypeView().show(tab)
        if (useWorkbenchMode().mode === 'agentic') useAgentic().showDocument('phenotyping')
        else workbench.openDocument('phenotyping')
      },
      { tab, observationId },
    )
  }
  try {
    await expect(page.locator('.app-shell')).toBeVisible()
    await expect(page.locator('.startup')).toHaveCount(0)
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().observations.length
        }),
      )
      .toBeGreaterThan(0)
    const fixture = await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      const [measurements, regressions, pointclouds] = await Promise.all([
        api()
          .GET('/api/v1/phenotyping/measurements', { params: { query: { latest: true } } })
          .then(unwrap),
        api().GET('/api/v1/raster-regressions').then(unwrap),
        api().GET('/api/v1/pointcloud/traits').then(unwrap),
      ])
      const classification = measurements.find(
        (row: { value_text?: string; class_probabilities?: unknown[] }) =>
          row.value_text && row.class_probabilities?.length,
      )
      const regression = regressions.at(-1)
      const pointcloud = pointclouds.at(-1)
      if (!classification || !regression || !pointcloud)
        throw new Error('Missing real scientific acceptance artifacts')
      return { classification, regression, pointcloud }
    })
    await open('models', fixture.classification.observation_id)
    const document = page.locator('.phenotype-document:visible')
    await expect(document.locator('.legacy-model-card')).toHaveCount(6)
    await document.screenshot({ path: join(screenshots, 'classic-models.png') })
    await open('results', fixture.classification.observation_id)
    const traitSelect = document.getByRole('combobox', { name: '指标', exact: true })
    await traitSelect.click()
    await page
      .getByRole('option', { name: fixture.classification.trait_label, exact: true })
      .click()
    const classificationRow = document
      .locator('.ph-table tbody tr')
      .filter({ hasText: fixture.classification.plot_code })
      .first()
    await expect(classificationRow).toContainText(fixture.classification.value_text)
    await classificationRow.locator('summary').click()
    await expect(classificationRow).toContainText('%')
    await document.screenshot({
      path: join(screenshots, 'classic-classification-probabilities.png'),
    })
    await document.getByRole('button', { name: '查看地图', exact: true }).click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await expect(page.locator('.map-legend:visible')).toContainText(
      fixture.classification.value_text,
    )
    await page.screenshot({ path: join(screenshots, 'classic-classification-map.png') })
    await open('pointcloud', fixture.pointcloud.observation_id)
    await expect(document.locator('.pc-metrics')).toBeVisible()
    await expect(document.locator('.pc-metrics')).not.toContainText('NaN')
    await expect(document.locator('.pc-chart svg polyline').first()).toBeVisible()
    await document.screenshot({ path: join(screenshots, 'classic-pointcloud.png') })
    await document.locator('.pc-evidence summary').click()
    await expect(document.locator('.pc-evidence p').first()).toBeVisible()
    await expect(document.locator('.pc-evidence')).toContainText(/候选|未验证|不/)
    await document.screenshot({ path: join(screenshots, 'classic-pointcloud-quality.png') })
    await open('rasterRegression', fixture.regression.observation_id)
    await expect(document.locator('.raster-regression-panel')).toBeVisible()
    await expect(document.locator('.raster-regression-panel .ph-table')).toHaveCount(2)
    await expect(document.locator('.raster-regression-panel .ph-table').first()).toContainText(
      '训练集',
    )
    await expect(document.locator('.raster-regression-panel .ph-table').first()).toContainText(
      '验证集',
    )
    await document.getByRole('button', { name: '查看预测图', exact: true }).scrollIntoViewIfNeeded()
    await document.screenshot({ path: join(screenshots, 'classic-raster-regression.png') })
    await document.getByRole('button', { name: '查看预测图', exact: true }).click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await expect(page.locator('.map-legend:visible')).toHaveCount(0)
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          return useWorkbench().activeDataset?.data.meta?.data_role
        }),
      )
      .toBe('regression_prediction')
    await page.screenshot({ path: join(screenshots, 'classic-prediction-map.png') })
    await page.getByRole('button', { name: 'Agentic', exact: true }).click()
    await open('rasterRegression', fixture.regression.observation_id)
    await expect(document.getByRole('button', { name: '查看预测图', exact: true })).toBeVisible()
    await document.getByRole('button', { name: '查看预测图', exact: true }).click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'agentic-prediction-map.png') })
    await open('results', fixture.classification.observation_id)
    await expect(document.locator('.ph-table tbody tr').first()).toBeVisible()
    await expect(page.locator('.el-message--error')).toHaveCount(0)
    expect(errors).toEqual([])
  } catch (error) {
    await writeFile(
      join(screenshots, 'diagnostics.json'),
      JSON.stringify(
        { url: page.url(), errors, consoleErrors, html: await page.content() },
        null,
        2,
      ),
    )
    await page.screenshot({ path: join(screenshots, 'failure.png') })
    throw error
  } finally {
    await app.close()
  }
})
