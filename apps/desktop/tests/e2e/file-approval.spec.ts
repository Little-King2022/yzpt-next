import { test, expect, _electron as electron } from '@playwright/test'
import { workbenchWindow } from './workbench-window'
import { existsSync } from 'node:fs'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { createServer, type ServerResponse } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { serveRecommendations } from './recommendationFixture'
import { artifact } from './style'

type Message = { role: string; content?: string; tool_call_id?: string }

function answer(response: ServerResponse, reply: string | { id: string; name: string; args: object }) {
  const base = { id: 'approval-fixture', created: 1, model: 'fixture' }
  response.writeHead(200, { 'content-type': 'text/event-stream' })
  const chunk = (delta: object, finish_reason: string | null = null) =>
    `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason }] })}\n\n`
  const delta = typeof reply === 'string' ? { content: reply } : { tool_calls: [{ index: 0, id: reply.id, type: 'function',
    function: { name: reply.name, arguments: JSON.stringify(reply.args) } }] }
  response.end(chunk({ role: 'assistant', ...delta }) + chunk({}, typeof reply === 'string' ? 'stop' : 'tool_calls') +
    'data: [DONE]\n\n')
}

for (const approved of [true, false]) {
  test(`permanent deletion waits for the user and is ${approved ? 'approved' : 'declined'}`, async () => {
    test.setTimeout(120_000)
    const root = await mkdtemp(join(tmpdir(), 'yzpt-approval-e2e-'))
    const workspace = join(root, '中文 项目')
    const name = approved ? '废弃 甲.txt' : '废弃 乙.txt'
    const model = createServer(async (request, response) => {
      const buffers: Buffer[] = []
      for await (const chunk of request) buffers.push(Buffer.from(chunk))
      const body = JSON.parse(Buffer.concat(buffers).toString('utf8'))
      if (serveRecommendations(body, response)) return
      if (!body.stream) {
        response.writeHead(200, { 'content-type': 'application/json' })
        response.end(JSON.stringify({ id: 'title', object: 'chat.completion', created: 1, model: 'fixture',
          choices: [{ index: 0, message: { role: 'assistant', content: '清理文件' }, finish_reason: 'stop' }] }))
        return
      }
      const messages = body.messages as Message[]
      if (JSON.stringify(messages).includes('Name this conversation')) return answer(response, '清理文件')
      const returned = (id: string) => messages.find((item) => item.role === 'tool' && item.tool_call_id === id)
      const removal = returned('remove')
      if (removal) return answer(response, removal.content?.includes('denied') ? '文件已保留' : '文件已永久删除')
      if (returned('files')) return answer(response, {
        id: 'remove', name: 'delete_files', args: { paths: [name], mode: 'permanent' },
      })
      return answer(response, { id: 'files', name: 'load_capability', args: { id: 'native_files' } })
    })
    await new Promise<void>((done) => model.listen(0, '127.0.0.1', done))
    const { port } = model.address() as AddressInfo
    const app = await electron.launch({
      args: [resolve('.')],
      env: {
        ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('YZPT_AGENT_'))),
        ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`,
        YZPT_USER_DATA: join(root, 'settings'),
      },
    })
    try {
      const page = await workbenchWindow(app)
      await expect(page.locator('.agentic-workspace.home .launcher')).toBeVisible({ timeout: 30_000 })
      async function request(path: string, method = 'GET', body?: object) {
        const connection = await page.evaluate(() => window.yzpt.backend())
        return await fetch(connection.baseUrl + path, {
          method,
          headers: { Authorization: `Bearer ${connection.token}`, 'Content-Type': 'application/json' },
          body: body ? JSON.stringify(body) : undefined,
        })
      }
      await app.evaluate(({ dialog }, selected) => {
        dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [selected] })
      }, workspace)
      await page.evaluate(() => window.yzpt.dialogs.open('directory'))
      const created = await request('/api/v1/workspace/create', 'POST', {
        path: workspace, name: '确认测试项目', code: 'CONFIRM', region_code: '320682',
      })
      expect(created.ok, await created.text()).toBe(true)
      const configured = await request('/api/v1/agent/profiles', 'PUT', {
        active_profile_id: 'fixture', profiles: [{ id: 'fixture', name: 'Fixture',
          base_url: `http://127.0.0.1:${port}/v1`, selected_model_id: 'fixture', models: [{ model_id: 'fixture' }] }],
      })
      expect(configured.ok, await configured.text()).toBe(true)
      const target = join(workspace, name)
      await writeFile(target, 'fixture')
      await page.reload()

      await page.getByRole('textbox', { name: '任务目标', exact: true }).fill(`永久删除 ${name}`)
      await page.getByRole('button', { name: '发送', exact: true }).click()
      const card = page.getByRole('group', { name: '永久删除', exact: true })
      await expect(card).toBeVisible({ timeout: 30_000 })
      await expect(card.getByRole('listitem')).toHaveText([name])
      expect(existsSync(target)).toBe(true)
      await page.screenshot({ path: artifact(`agentic-approval-${approved ? 'approve' : 'decline'}`) })

      await card.getByRole('button', { name: approved ? '永久删除' : '保留', exact: true }).click()
      await expect(page.getByText(approved ? '文件已永久删除' : '文件已保留', { exact: true })).toBeVisible({ timeout: 30_000 })
      await expect(card).toHaveCount(0)
      expect(existsSync(target)).toBe(!approved)
    } finally {
      await app.close().catch(() => {})
      model.closeAllConnections()
      model.close()
    }
  })
}
