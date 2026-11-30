import { expect, test, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { createHash } from 'node:crypto'
import { access, copyFile, mkdir, mkdtemp, readFile, unlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

const seed = process.env.YZPT_DEMO_SEED
const agentConfigDirectory = process.env.YZPT_E2E_REAL_AGENT_CONFIG

test('real RGB data through the Classic batch and frozen selection controls', async () => {
  test.skip(!seed, 'Requires the local Yancheng research demo seed')
  test.setTimeout(agentConfigDirectory ? 400_000 : 240_000)
  const settings = await mkdtemp(join(tmpdir(), 'yzpt-trial-workflow-'))
  let modelProfiles: { active_profile_id: string; profiles: { id: string; credential_ref?: string }[] } | undefined
  let copiedCredential: string | undefined
  if (agentConfigDirectory) {
    const original = JSON.parse(await readFile(join(agentConfigDirectory, 'settings.json'), 'utf8'))
    modelProfiles = original.agent_profiles
    const active = modelProfiles?.profiles.find((profile) => profile.id === modelProfiles?.active_profile_id)
    if (modelProfiles && active) modelProfiles = { ...modelProfiles, profiles: [active] }
    const reference = active?.credential_ref
    if (reference) {
      const hash = createHash('sha256').update(reference).digest('hex')
      const directory = join(agentConfigDirectory, 'credentials')
      for (const suffix of process.platform === 'win32' ? ['.key', '.dpapi'] : ['.key']) {
        const name = hash + suffix
        const source = join(directory, name)
        if (!(await access(source).then(() => true, () => false))) continue
        await mkdir(join(settings, 'credentials'))
        copiedCredential = join(settings, 'credentials', name)
        await copyFile(source, copiedCredential)
        break
      }
    }
  }
  await writeFile(
    join(settings, 'settings.json'),
    JSON.stringify({
      theme: 'light',
      demo_seed_path: seed,
      ...(modelProfiles ? { agent_profiles: modelProfiles } : {}),
    }),
  )
  const digest = async () =>
    createHash('sha256')
      .update(await readFile(join(seed!, 'yzpt.db')))
      .digest('hex')
  const seedHash = await digest()
  const env = {
    ...process.env,
    YZPT_USER_DATA: settings,
    ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
  }
  const launch = () => electron.launch({ args: [resolve('.')], env })
  let app = await launch()
  const errors: string[] = []
  try {
    let page = await workbenchWindow(app)
    page.on('pageerror', (error) => errors.push(error.message))
    await expect(page.locator('.startup')).toHaveCount(0)
    await page.getByTestId('demo-title-enter').click()
    await expect(page.getByTestId('demo-bar')).toBeVisible()
    const classic = page.getByRole('button', { name: 'Classic', exact: true })
    if ((await classic.getAttribute('aria-pressed')) !== 'true') await classic.click()
    await page.getByTestId('demo-scene-measurements').click()
    const panel = page.locator('.phenotype-document:visible')
    await panel.getByRole('tab', { name: '试验设计' }).click()
    const layout = panel
      .locator('.ph-card')
      .filter({ has: page.getByRole('heading', { name: '试验主布局' }) })
    await expect(layout.getByRole('combobox', { name: '参考观测' })).not.toHaveValue('')
    await layout.getByRole('button', { name: '预检', exact: true }).click()
    await expect(layout.getByText(/试验小区/).first()).toBeVisible()
    await layout.getByRole('button', { name: '保存', exact: true }).click()
    await expect(layout.getByRole('button', { name: '保存', exact: true })).toBeDisabled()

    const credentials = await page.evaluate(() => window.yzpt.backend())
    const read = async (path: string) => {
      const response = await fetch(credentials.baseUrl + '/api/v1' + path, {
        headers: { Authorization: `Bearer ${credentials.token}` },
      })
      expect(response.ok).toBe(true)
      return response.json()
    }
    const observations: { id: string; name: string }[] = await read('/observations')
    const datasets: { parent_id: string; name: string; data: { meta?: { data_role?: string } } }[] =
      await read('/datasets')
    const rgb = observations
      .map((row) => ({
        ...row,
        dataset: datasets.find(
          (data) => data.parent_id === row.id && data.data.meta?.data_role === 'rgb',
        ),
      }))
      .filter((row) => row.dataset)
    expect(rgb.length).toBeGreaterThanOrEqual(2)
    await panel.getByRole('tab', { name: '参数解析' }).click()
    for (const row of rgb) {
      const source = panel.locator('.ph-source-row').filter({ hasText: row.name })
      await source.getByRole('checkbox').check()
      await source.getByRole('combobox').click()
      await page
        .getByRole('option', { name: row.dataset!.name, exact: true })
        .filter({ has: page.getByText('RGB', { exact: true }) })
        .click()
    }
    await panel.getByRole('button', { name: '预检', exact: true }).click()
    await expect(panel.getByText('可执行', { exact: true })).toHaveCount(rgb.length)
    await panel.getByRole('button', { name: '开始解析', exact: true }).click()
    await panel.getByRole('button', { name: '计算批次', exact: true }).click()
    const batch = panel
      .locator('.ph-card')
      .filter({ has: page.getByRole('heading', { name: '计算批次' }) })
    await expect
      .poll(
        async () => {
          await batch.getByRole('button', { name: '刷新', exact: true }).click()
          return batch
            .locator('.ph-count')
            .filter({ hasText: /^已发布$/ })
            .count()
        },
        { timeout: 150_000, intervals: [1000, 2000, 3000] },
      )
      .toBe(rgb.length)
    await expect(panel.getByRole('heading', { name: '结果矩阵' })).toBeVisible()

    await panel.getByRole('tab', { name: '材料鉴选' }).click()
    await panel.getByRole('textbox', { name: '清单名称' }).fill('盐城影像小区鉴选')
    await panel.getByRole('combobox', { name: '小区范围', exact: true }).selectOption('plot')
    for (const row of rgb) await panel.getByRole('checkbox', { name: row.name }).check()
    const metric = panel.getByRole('combobox', { name: '指标', exact: true })
    const coverage = await metric
      .locator('option')
      .filter({ hasText: '植被覆盖度' })
      .first()
      .getAttribute('value')
    expect(coverage).toBeTruthy()
    await metric.selectOption(coverage!)
    await panel.getByRole('spinbutton', { name: '下限' }).fill('0')
    const saved = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        response.url().endsWith('/workflow/selection') &&
        response.ok(),
    )
    await panel.getByRole('button', { name: '保存鉴选清单' }).click()
    const selectionId = (await (await saved).json()).id as string
    await expect(panel.getByRole('heading', { name: '盐城影像小区鉴选' })).toBeVisible()
    await panel.locator('.wf-entry summary').first().click()
    await panel.getByRole('textbox', { name: '理由', exact: true }).fill('本轮影像证据复核')
    await panel
      .locator('.wf-entry[open]')
      .getByRole('button', { name: '保存', exact: true })
      .click()
    await expect(panel.getByText('本轮影像证据复核', { exact: true })).toBeVisible()
    await panel.getByRole('button', { name: '生成报告', exact: true }).click()
    await expect
      .poll(
        async () =>
          (await read('/reports')).find((report: { selection_ids: string[] }) =>
            report.selection_ids?.includes(selectionId),
          )?.id,
        { timeout: 60_000 },
      )
      .toBeTruthy()

    if (agentConfigDirectory) {
      const modes = page.getByRole('group', { name: '工作模式' })
      await modes.getByRole('button', { name: 'Agentic', exact: true }).click()
      await page.getByRole('button', { name: '新任务', exact: true }).first().click()
      const composer = page.locator('.composer textarea')
      await composer.fill(
        `软件验收：加载 phenotype_analysis。先调用 read_trial_selection（selection_id=${selectionId}），再调用 submit_selection_report（selection_id=${selectionId}，title=盐城鉴选 Agentic 验收）。报告提交后回复已有的作业 ID。两步即可，保留现有清单和决定。`,
      )
      const request = page.waitForResponse(
        (response) =>
          response.request().method() === 'POST' &&
          response.url().endsWith('/agent/runs') &&
          response.ok(),
      )
      await composer.press('Enter')
      const runId = (await (await request).json()).id as string
      await expect
        .poll(async () => (await read(`/agent/runs/${runId}`)).status, {
          timeout: 170_000,
          intervals: [1000, 2000, 4000],
        })
        .toMatch(/^(completed|failed|cancelled|budget_exhausted|interrupted)$/)
      const run = await read(`/agent/runs/${runId}`)
      expect(run.status, String(run.error_code || '')).toBe('completed')
      const tasks: { tool_name: string; status: string }[] = await read(
        `/agent/runs/${runId}/tasks`,
      )
      expect(
        tasks.filter((task) => task.status === 'succeeded').map((task) => task.tool_name),
      ).toEqual(expect.arrayContaining(['read_trial_selection', 'submit_selection_report']))
      await expect
        .poll(
          async () =>
            (await read('/reports')).find(
              (report: { selection_ids: string[]; title: string }) =>
                report.title === '盐城鉴选 Agentic 验收' &&
                report.selection_ids.includes(selectionId),
            )?.id,
          { timeout: 60_000 },
        )
        .toBeTruthy()
      await modes.getByRole('button', { name: 'Classic', exact: true }).click()
    }

    await app.close()
    app = await launch()
    page = await workbenchWindow(app)
    page.on('pageerror', (error) => errors.push(error.message))
    await expect(page.locator('.startup')).toHaveCount(0)
    await expect(page.getByTestId('demo-bar')).toBeVisible()
    const reopenedClassic = page
      .getByRole('group', { name: '工作模式' })
      .getByRole('button', { name: 'Classic', exact: true })
    if ((await reopenedClassic.getAttribute('aria-pressed')) !== 'true')
      await reopenedClassic.click()
    await page.locator('.ribbon').getByText('视图', { exact: true }).click()
    await page.locator('.ribbon').getByRole('button', { name: '任务中心', exact: true }).click()
    const reportTitle = agentConfigDirectory ? '盐城鉴选 Agentic 验收' : '盐城影像小区鉴选'
    const row = page
      .locator('.task-center:visible tbody tr')
      .filter({ hasText: reportTitle })
      .first()
    await row.getByRole('button', { name: '查看结果', exact: true }).click()
    await expect(page.getByRole('heading', { name: '盐城影像小区鉴选' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'evidence.json', exact: true })).toBeVisible()
    expect(await digest()).toBe(seedHash)
    expect(errors).toEqual([])
  } finally {
    await app.close()
    if (copiedCredential) await unlink(copiedCredential)
  }
})
