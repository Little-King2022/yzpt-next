import { test, expect, _electron as electron, type ElectronApplication, type Page } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { execFileSync } from 'node:child_process'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

function holdRequest() {
  let release!: () => void
  const untilReleased = new Promise<void>((resolve) => {
    release = resolve
  })
  return { untilReleased, release }
}

function openDesktop(settings: string) {
  return electron.launch({
    args: [resolve('.')],
    env: {
      ...process.env,
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: settings,
    },
  })
}

async function launchPage(app: ElectronApplication) {
  const isSplash = (page: Page) => page.url().endsWith('/launch.html')
  return app.windows().find(isSplash) ?? app.waitForEvent('window', { predicate: isSplash })
}

async function projectFixture(...options: string[]) {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-workspace-load-'))
  return JSON.parse(
    execFileSync(
      resolve(
        process.platform === 'win32'
          ? '../../backend/.venv/Scripts/python.exe'
          : '../../backend/.venv/bin/python',
      ),
      [
        resolve('../../backend/tests/create_presentation_fixture.py'),
        directory,
        '--classic-result',
        ...options,
      ],
      {
        env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: resolve('../../backend') },
        encoding: 'utf8',
      },
    ),
  ) as { settings: string; project: string; observations: { id: string; rgb: string }[] }
}

test('project loading advances through the foreground work and recovers from a failed read', async () => {
  test.setTimeout(180000)
  const fixture = await projectFixture()
  const app = await openDesktop(fixture.settings)
  const openGate = holdRequest()
  const startupGate = holdRequest()
  const agentGate = holdRequest()
  const plotsGate = holdRequest()
  const backgroundGate = holdRequest()
  try {
    await app.context().route(
      '**/api/v1/workspace/bootstrap',
      async (route) => {
        await startupGate.untilReleased
        await route.continue()
      },
      { times: 1 },
    )
    await app.context().route('**/api/v1/agent/snapshot', async (route) => {
      await agentGate.untilReleased
      await route.continue()
    }, { times: 1 })
    const [page, splash] = await Promise.all([workbenchWindow(app), launchPage(app)])
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await splash.emulateMedia({ reducedMotion: 'reduce' })
    const mainWindow = await app.browserWindow(page)
    const splashWindow = await app.browserWindow(splash)
    const launch = splash.locator('#launch-screen')
    await expect(launch).toHaveAttribute('data-phase', 'structure')
    await expect.poll(() => splashWindow.evaluate((window) => window.isVisible())).toBe(true)
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)
    const splashSize = await splashWindow.evaluate(window => ({ outer: window.getSize(), content: window.getContentSize() }))
    await test.info().attach('splash-window-bounds', { body: JSON.stringify(splashSize), contentType: 'application/json' })
    // Native bounds and client bounds differ by a few pixels on the Windows test desktop.
    expect(Math.abs(splashSize.outer[0] - 840)).toBeLessThanOrEqual(4)
    expect(Math.abs(splashSize.outer[1] - 430)).toBeLessThanOrEqual(4)
    const progress = launch.getByRole('progressbar', { name: '启动进度' })
    await expect(progress).toHaveText(/^\d+%$/)
    await expect(launch.locator('.load-meter-track')).toHaveCount(0)
    await progress.evaluate((node) => {
      node.addEventListener('animationstart', (event) => {
        if ((event as AnimationEvent).animationName === 'launch-number-in')
          node.setAttribute('data-fading', 'true')
      })
    })
    const phase = launch.locator('.launch-phase')
    await phase.evaluate((node) => {
      node.addEventListener('animationstart', (event) => {
        const name = (event as AnimationEvent).animationName
        if (name === 'launch-phase-in') node.setAttribute('data-fading-in', 'true')
        if (name === 'launch-phase-out') node.setAttribute('data-fading-out', 'true')
      })
    })
    const currentProgress = async () => Number(await progress.getAttribute('aria-valuenow'))
    const initialProgress = await currentProgress()
    await expect.poll(currentProgress).toBeGreaterThan(initialProgress)
    expect(await currentProgress()).toBeLessThan(100)
    await expect(launch).toHaveAttribute('data-phase', 'structure')
    await expect(splash.locator('html')).toHaveAttribute('data-motion', 'full')
    const scanTime = () =>
      launch
        .locator('.launch-scan')
        .evaluate((node) => Number(node.getAnimations()[0]?.currentTime ?? -1))
    const firstFrame = await scanTime()
    expect(firstFrame).toBeGreaterThanOrEqual(0)
    await expect.poll(scanTime).toBeGreaterThan(firstFrame)
    await expect(progress).toHaveAttribute('data-fading', 'true')
    await splash.screenshot({ path: test.info().outputPath('startup-percentage.png') })
    await progress.evaluate((meter) => {
      const observer = new MutationObserver(() => {
        if (meter.getAttribute('aria-valuenow') === '100') {
          console.debug('launch progress reached 100')
          observer.disconnect()
        }
      })
      observer.observe(meter, { attributeFilter: ['aria-valuenow'] })
    })
    const completed = splash.waitForEvent('console', {
      predicate: (message) => message.text() === 'launch progress reached 100',
    })
    const splashClosed = splash.waitForEvent('close')
    const agentRequested = page.waitForRequest('**/api/v1/agent/snapshot')
    startupGate.release()
    await agentRequested
    await expect(launch).toHaveAttribute('data-phase', 'view')
    await expect(phase).toHaveAttribute('data-fading-in', 'true')
    await expect(phase).toHaveAttribute('data-fading-out', 'true')
    await expect(phase).toHaveText('正在准备工作台')
    const preparingProgress = await currentProgress()
    await expect.poll(currentProgress).toBeGreaterThan(preparingProgress)
    await expect(launch).toHaveAttribute('data-phase', 'view')
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)
    agentGate.release()
    await Promise.all([completed, splashClosed])
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(true)
    await expect(page.locator('.title strong')).toHaveText('显示回归项目')
    await page.getByRole('button', { name: 'Classic', exact: true }).click()
    await expect(page.locator('.ribbon')).toBeVisible()
    const initial = fixture.observations[0]
    const view = { center: [13101000, 3495000], resolution: 2, rotation: 0.4 }
    const { baseUrl, token } = await page.evaluate(() => window.yzpt.backend())
    const saved = await fetch(baseUrl + '/api/v1/view-state', {
      method: 'PUT',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ observation_id: initial.id, dataset_id: initial.rgb, map_view: view }),
    })
    expect(saved.ok).toBe(true)

    await app.evaluate(({ dialog }, path) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path] })
    }, fixture.project)
    let openCount = 0
    await page.route('**/api/v1/workspace/open', async (route) => {
      openCount++
      await openGate.untilReleased
      await route.continue()
    })
    await page.route('**/api/v1/plots?*', async (route) => {
      await plotsGate.untilReleased
      await route.continue()
    })
    const background = /\/api\/v1\/(jobs\/snapshot|agent\/snapshot|observation-stats)$/
    await page.route(background, async (route) => {
      await backgroundGate.untilReleased
      await route.continue()
    })

    const loading = page.getByTestId('workspace-loading')
    await page.keyboard.press('ControlOrMeta+o')
    await expect(loading).toHaveAttribute('data-phase', 'open')
    await expect(loading.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0')
    await expect(loading.getByText('正在打开项目')).toBeVisible()
    const skeletonTime = () =>
      loading
        .locator('.rail-heading')
        .first()
        .evaluate((node) => Number(node.getAnimations({ subtree: true })[0]?.currentTime ?? -1))
    const shimmerFrame = await skeletonTime()
    expect(shimmerFrame).toBeGreaterThanOrEqual(0)
    await expect.poll(skeletonTime).toBeGreaterThan(shimmerFrame)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    const settings = page.locator('.settings-dialog')
    await settings.getByRole('tab', { name: '外观', exact: true }).click()
    await settings.getByRole('button', { name: '跟随系统', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'reduced')
    await expect.poll(skeletonTime).toBe(-1)
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'full')
    await settings.getByRole('button', { name: '减少动态效果', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'reduced')
    const preferenceSaved = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/v1/settings') &&
        response.request().method() === 'PUT' &&
        response.request().postDataJSON()?.preferences?.appearance?.motion === 'full',
    )
    await settings.getByRole('button', { name: '开启', exact: true }).click()
    expect((await (await preferenceSaved).json()).preferences.appearance.motion).toBe('full')
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'full')
    await page.keyboard.press('Escape')
    await page.keyboard.press('ControlOrMeta+o')
    openGate.release()

    await expect(loading).toHaveAttribute('data-phase', 'observation')
    await expect(loading.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '75')
    await expect(loading.getByText('显示回归项目')).toBeVisible()
    plotsGate.release()

    await expect(loading).toHaveCount(0)
    await expect(page.locator('.ribbon')).toBeVisible()
    await expect(page.locator('.explorer .observation-row.active')).toHaveCount(1)
    await expect
      .poll(() =>
        page.evaluate(async () => {
          const { useWorkbench } = await import('/src/stores/workbench.ts' as string)
          const store = useWorkbench()
          return {
            observation: store.observationId,
            layer: store.datasetId,
            rotation: store.mapView.rotation,
          }
        }),
      )
      .toEqual({ observation: initial.id, layer: initial.rgb, rotation: view.rotation })
    expect(openCount).toBe(1)
    backgroundGate.release()
    await page.unroute(background)

    await page.route(
      '**/api/v1/workspace/bootstrap',
      (route) =>
        route.fulfill({
          status: 503,
          json: { title: '暂时无法读取项目', status: 503, code: 'fixture_unavailable' },
        }),
      { times: 1 },
    )
    await page.keyboard.press('ControlOrMeta+o')
    await expect(loading.getByRole('alert')).toContainText('暂时无法读取项目')
    await expect(page.locator('.ribbon')).toBeHidden()
    await loading.getByRole('button', { name: '重试', exact: true }).click()
    await expect(loading).toHaveCount(0)
    await expect(page.locator('.explorer .observation-row.active')).toHaveCount(1)
    expect(openCount).toBe(2)
  } finally {
    startupGate.release()
    agentGate.release()
    openGate.release()
    plotsGate.release()
    backgroundGate.release()
    await app.close()
  }
})

test('Classic startup keeps the main window hidden through the draft choice and first map render', async () => {
  test.setTimeout(180000)
  const fixture = await projectFixture('--classic-startup')
  const app = await openDesktop(fixture.settings)
  const startupGate = holdRequest()
  const tileGate = holdRequest()
  const classicModuleGate = holdRequest()
  let classicModuleRequested = false
  try {
    await app.context().route('**/src/workbench/ClassicWorkbench.vue*', async (route) => {
      classicModuleRequested = true
      await classicModuleGate.untilReleased
      await route.continue()
    })
    await app.context().route('**/api/v1/workspace/bootstrap', async (route) => {
      await startupGate.untilReleased
      await route.continue()
    }, { times: 1 })
    await app.context().route('**/api/v1/tiles/**', async (route) => {
      await tileGate.untilReleased
      await route.continue()
    })
    const dialog = await app.evaluateHandle(({ dialog }) => {
      let choose!: (response: number) => void
      const answer = new Promise<Electron.MessageBoxReturnValue>((resolve) => {
        choose = (response) => resolve({ response, checkboxChecked: false })
      })
      const prompt = { calls: 0, choose }
      dialog.showMessageBox = async () => {
        prompt.calls++
        return answer
      }
      return prompt
    })
    const [page, splash] = await Promise.all([workbenchWindow(app), launchPage(app)])
    const mainWindow = await app.browserWindow(page)
    const launch = splash.locator('#launch-screen')
    await expect(launch).toHaveAttribute('data-phase', 'structure')
    const firstTile = page.waitForRequest('**/api/v1/tiles/**')
    startupGate.release()
    await expect.poll(() => dialog.evaluate((prompt) => prompt.calls)).toBe(1)
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)
    await dialog.evaluate((prompt) => prompt.choose(1))
    await expect.poll(() => classicModuleRequested).toBe(true)
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)
    classicModuleGate.release()
    await firstTile
    await expect(launch).toHaveAttribute('data-phase', 'view')
    const progress = launch.getByRole('progressbar')
    const firstProgress = Number(await progress.getAttribute('aria-valuenow'))
    await expect.poll(async () => Number(await progress.getAttribute('aria-valuenow'))).toBeGreaterThan(firstProgress)
    await expect(launch).toHaveAttribute('data-phase', 'view')
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)

    const splashClosed = splash.waitForEvent('close')
    tileGate.release()
    await splashClosed
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(true)
    await expect(page.locator('.ribbon')).toBeVisible()
    await expect(page.locator('.map-canvas')).toHaveAttribute('aria-busy', 'false')
    expect(await page.evaluate(() => performance.getEntriesByName('yzpt:map-ready').length)).toBe(1)
  } finally {
    startupGate.release()
    tileGate.release()
    classicModuleGate.release()
    await app.close()
  }
})

test('home startup does not load the Classic workbench or ribbon modules', async () => {
  const settings = await mkdtemp(join(tmpdir(), 'yzpt-home-module-startup-'))
  const app = await openDesktop(settings)
  const gate = holdRequest()
  const requested: string[] = []
  try {
    await app.context().route(/\/src\/(workbench\/ClassicWorkbench|ribbon\/Ribbon)\.vue/, async (route) => {
      requested.push(route.request().url())
      await gate.untilReleased
      await route.continue()
    })
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    const mainWindow = await app.browserWindow(page)
    await expect.poll(() => mainWindow.evaluate(window => window.isVisible())).toBe(true)
    expect(requested).toEqual([])
    expect(await page.evaluate(() => performance.getEntriesByType('resource')
      .filter(entry => /\/src\/(workbench\/ClassicWorkbench|ribbon\/Ribbon)\.vue/.test(entry.name)).length)).toBe(0)
  } finally {
    gate.release()
    await app.close()
  }
})

test('failed startup hands off to the workspace retry screen', async () => {
  const settings = await mkdtemp(join(tmpdir(), 'yzpt-startup-error-'))
  const app = await openDesktop(settings)
  const startupGate = holdRequest()
  try {
    await app.context().route('**/api/v1/workspace/bootstrap', async (route) => {
      await startupGate.untilReleased
      await route.fulfill({
        status: 503,
        json: { title: '暂时无法读取项目', status: 503, code: 'fixture_unavailable' },
      })
    }, { times: 1 })
    const [page, splash] = await Promise.all([workbenchWindow(app), launchPage(app)])
    const mainWindow = await app.browserWindow(page)
    await expect(splash.locator('#launch-screen')).toHaveAttribute('data-phase', 'structure')
    expect(Number(await splash.getByRole('progressbar').getAttribute('aria-valuenow'))).toBeLessThan(100)
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(false)
    const splashClosed = splash.waitForEvent('close')
    startupGate.release()
    await splashClosed
    expect(await mainWindow.evaluate((window) => window.isVisible())).toBe(true)
    const loading = page.getByTestId('workspace-loading')
    await expect(loading.getByRole('alert')).toContainText('暂时无法读取项目')
    await loading.getByRole('button', { name: '重试', exact: true }).click()
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    await expect(loading).toHaveCount(0)
  } finally {
    startupGate.release()
    await app.close()
  }
})
