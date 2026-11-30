import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { cp, mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const seed = process.env.YZPT_DEMO_SEED

test('real demo scenes, free edits, reset and exit share an isolated workspace', async () => {
  test.skip(!seed, 'Requires a locally prepared real demo seed')
  test.setTimeout(180000)
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-demo-ui-'))
  const previous = join(directory, '演示前项目')
  await cp(seed!, previous, { recursive: true })
  await writeFile(join(directory, 'settings.json'), JSON.stringify({
    last_workspace: previous,
    recent: [previous],
    theme: 'light',
    demo_seed_path: seed,
  }))
  const screenshots = resolve('../../artifacts/demo/ui')
  await mkdir(screenshots, { recursive: true })
  const digest = async () => createHash('sha256').update(await readFile(join(seed!, 'yzpt.db'))).digest('hex')
  const before = await digest()
  const app = await electron.launch({
    args: [resolve('.')],
    env: { ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory },
  })
  const page = await workbenchWindow(app)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  const scene = (id: string) => page.getByTestId(`demo-scene-${id}`)
  const state = () => page.evaluate(async () => {
    const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
    const store = useWorkbench()
    return { path: store.workspace.path, name: store.workspace.project?.name, observation: store.observationId, plots: store.collection.features.length, recent: store.recent }
  })
  const waitForRaster = async () => {
    await expect(page.locator('.map-canvas:visible')).toHaveAttribute('aria-busy', 'false')
    await expect.poll(() => page.evaluate(() => {
      let pixels = 0
      for (const canvas of document.querySelectorAll<HTMLCanvasElement>('.map-canvas .ol-layer canvas')) {
        if (!canvas.getClientRects().length || !canvas.width || !canvas.height) continue
        const context = canvas.getContext('2d')
        if (!context) continue
        const data = context.getImageData(0, 0, canvas.width, canvas.height).data
        for (let index = 3; index < data.length; index += 64) if (data[index] > 240) pixels++
      }
      return pixels
    }), { timeout: 20000 }).toBeGreaterThan(2000)
  }
  try {
    await expect(page.locator('.startup')).toHaveCount(0)
    await expect(page.getByTestId('demo-title-enter')).toBeVisible()
    await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      unwrap(await api().PUT('/api/v1/project', { body: { name: '演示前项目', default_params: {} } }))
    })
    await page.getByTestId('demo-title-enter').click()
    await expect(page.getByTestId('demo-bar')).toBeVisible()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await expect.poll(async () => (await state()).plots).toBeGreaterThan(0)
    await waitForRaster()
    const first = (await state()).path
    expect(first).not.toBe(previous)
    expect(first).not.toBe(seed)
    await page.screenshot({ path: join(screenshots, 'demo-map.png') })

    await scene('plots').click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await waitForRaster()
    await scene('measurements').click()
    await expect(page.locator('.phenotype-document:visible .ph-table tbody tr').first()).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'demo-measurements.png') })
    await scene('models').click()
    await expect(page.locator('.legacy-model-card:visible')).toHaveCount(6)
    await scene('pointcloud').click()
    await expect(page.locator('.pc-metrics:visible')).toContainText('94')
    await expect(page.locator('.pc-chart:visible svg polyline').first()).toBeVisible()
    await page.screenshot({ path: join(screenshots, 'demo-pointcloud.png') })
    await scene('regression').click()
    const regression = page.locator('.raster-regression-panel:visible')
    await expect(regression.locator('.ph-table').first()).toContainText('验证集')
    await expect(regression.locator('.ph-table').first()).toContainText('-')
    await page.screenshot({ path: join(screenshots, 'demo-regression.png') })
    await regression.getByRole('button', { name: '查看预测图', exact: true }).click()
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await waitForRaster()
    await page.screenshot({ path: join(screenshots, 'demo-prediction.png') })

    await scene('agentic').click()
    await expect(page.locator('.conversation:visible .user-bubble').first()).toBeVisible()
    await expect(page.locator('.conversation:visible')).toContainText(/覆盖度|真实测量|科学工具/)
    await expect(page.locator('.conversation:visible .assistant .markdown-body').last()).toContainText(/相关|覆盖度|Pearson/)
    await page.screenshot({ path: join(screenshots, 'demo-agentic.png') })
    await page.reload()
    await expect(page.getByTestId('demo-bar')).toBeVisible()
    await expect.poll(async () => (await state()).path).toBe(first)

    await page.evaluate(async () => {
      const { api, unwrap } = await import('/src/api/client.ts' as string)
      unwrap(await api().PUT('/api/v1/project', { body: { name: '演示中的自由修改', default_params: {} } }))
    })
    await page.getByTestId('demo-reset').click()
    await page.getByRole('alertdialog').getByRole('button', { name: '重置', exact: true }).click()
    await expect.poll(async () => (await state()).path).not.toBe(first)
    await expect.poll(async () => (await state()).name).not.toBe('演示中的自由修改')
    await expect(page.locator('.map-canvas:visible')).toBeVisible()
    await page.getByTestId('demo-exit').click()
    await expect(page.getByTestId('demo-bar')).toHaveCount(0)
    await expect.poll(async () => (await state()).path).toBe(previous)
    await expect.poll(async () => (await state()).name).toBe('演示前项目')
    expect((await state()).recent).toEqual([previous])
    expect(await digest()).toBe(before)
    expect(errors).toEqual([])
    await expect(page.locator('.el-message--error')).toHaveCount(0)
    await writeFile(join(screenshots, 'acceptance.json'), JSON.stringify({ status: 'passed', seed, source_database_unchanged: true, first_session: first, restored_workspace: previous, errors }, null, 2))
  } catch (error) {
    await page.screenshot({ path: join(screenshots, 'failure.png') })
    await writeFile(join(screenshots, 'diagnostics.json'), JSON.stringify({ errors, state: await state() }, null, 2))
    throw error
  } finally {
    await app.close()
  }
})
