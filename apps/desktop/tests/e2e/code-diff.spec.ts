import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { createServer } from 'node:http'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { artifact } from './style'
import { serveRecommendations } from './recommendationFixture'

test('Agentic restores a read-only repair diff and switches its layout', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-diff-e2e-'))
  const path = 'backend/app/phenotyping/height.py'
  const patch = [
    '--- a/' + path,
    '+++ b/' + path,
    '@@ -3 +3 @@',
    '-ground = old_model(samples)',
    '+ground = estimate_dtm(samples)',
    '@@ -24 +24 @@',
    '-height = surface - previous_ground',
    '+height = (surface - ground).clip(min=0)',
    '',
  ].join('\n')
  const server = createServer(async (request, response) => {
    const chunks: Buffer[] = []
    for await (const chunk of request) chunks.push(Buffer.from(chunk))
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    if (serveRecommendations(body, response)) return
    const choice = { role: 'assistant', content: '地面高程修订' }
    if (!body.stream) {
      response.writeHead(200, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify({
        id: 'diff', object: 'chat.completion', created: 1, model: 'fixture',
        choices: [{ index: 0, message: choice, finish_reason: 'stop' }],
      }))
      return
    }
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    const chunk = (delta: object, finish_reason: string | null) =>
      `data: ${JSON.stringify({
        id: 'diff', object: 'chat.completion.chunk', created: 1, model: 'fixture',
        choices: [{ index: 0, delta, finish_reason }],
      })}\n\n`
    response.end(chunk(choice, null) + chunk({}, 'stop') + 'data: [DONE]\n\n')
  })
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done))
  const { port } = server.address() as { port: number }
  const app = await electron.launch({
    args: [resolve('.')],
    env: {
      ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
      ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
      YZPT_USER_DATA: directory,
    },
  })
  try {
    const page = await workbenchWindow(app)
    await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible()
    await page.evaluate(async (port) => {
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      await useAgent().saveProfiles({
        active_profile_id: 'fixture',
        profiles: [{ id: 'fixture', name: 'Fixture', provider: 'openai-compatible', selected_model_id: 'fixture',
          models: [{ model_id: 'fixture' }], base_url: `http://127.0.0.1:${port}/v1` }],
      })
    }, port)
    const lookups: (string | null)[] = []
    await page.route('**/api/v1/agent/backend-repairs/archived-repair*', (route) => {
      const requestedPath = new URL(route.request().url()).searchParams.get('path')
      lookups.push(requestedPath)
      return route.fulfill({ json: { state: 'applied', paths: [path], diff: requestedPath ? patch : null } })
    })
    await page.route('**/api/v1/agent/runs/*/agui?**', async (route) => {
      const response = await route.fetch()
      const stream = await response.text()
      const lastId = Math.max(0, ...Array.from(stream.matchAll(/^id: (\d+)$/gm), (match) => Number(match[1])))
      const snapshot = {
        type: 'ACTIVITY_SNAPSHOT', activityType: 'yzpt.code_change', messageId: 'code-archived-repair',
        content: { path, diff: '', truncated: true, repair_id: 'archived-repair', repair_state: 'queued', editable: false },
      }
      const removedDraft = {
        type: 'ACTIVITY_SNAPSHOT', activityType: 'yzpt.code_change', messageId: 'draft-trash',
        content: { path: 'review.py', diff: '', file_action: 'delete', mode: 'trash', editable: false },
      }
      const tail = [snapshot, removedDraft]
        .map((event, index) => `id: ${lastId + index + 1}\ndata: ${JSON.stringify(event)}\n\n`)
        .join('')
      await route.fulfill({ response, body: stream + tail })
    }, { times: 1 })
    await page.getByRole('textbox', { name: '任务目标', exact: true }).fill('检查高程修订')
    await page.getByRole('button', { name: '发送', exact: true }).click()
    const changes = page.getByRole('region', { name: '代码变更', exact: true })
    const change = changes.filter({ hasText: path })
    const removed = changes.filter({ hasText: 'review.py' })
    await expect(removed.getByRole('status')).toHaveText('已移至回收站')
    await expect(removed.getByRole('button')).toHaveCount(0)
    await expect(change.getByRole('status')).toHaveText('已应用')
    expect(lookups).toEqual([null])
    await change.getByRole('button', { name: /height\.py/ }).click()
    const body = change.getByRole('region', { name: '补丁内容', exact: true })
    await expect(body.locator('[data-line-type="change-addition"][data-line="3"]')).toContainText('estimate_dtm')
    await expect(body.locator('[data-line-type="change-deletion"][data-line="3"]')).toContainText('old_model')
    await expect(body.locator('pre[data-diff-type="single"]')).toBeVisible()
    await change.getByRole('button', { name: '并排', exact: true }).click()
    await expect(body.locator('pre[data-diff-type="split"]')).toBeVisible()
    await change.getByRole('button', { name: '下一处变更', exact: true }).click()
    await expect(body.locator('[data-line-type="change-addition"][data-line="24"]')).toContainText('clip(min=0)')
    await expect(change.getByRole('button', { name: '打开代码草稿', exact: true })).toHaveCount(0)
    expect(lookups).toEqual([null, path])
    await page.screenshot({ path: artifact('agentic-code-diff') })
  } finally {
    await app.close().catch(() => {})
    server.closeAllConnections()
    server.close()
  }
})
