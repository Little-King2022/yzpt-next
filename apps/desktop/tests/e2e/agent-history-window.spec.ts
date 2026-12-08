import { test, expect, _electron as electron, type Page } from '@playwright/test'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { workbenchWindow } from './workbench-window'

const answer = (index: number) => Array.from({ length: 8 }, (_, line) => `完整历史 virtual-${index} 第${line}段。`).join('\n\n')
async function fixture(page: Page, count: number, shortTail = false) {
  const requested: number[] = []
  let binding = { workspace_id: '', workspace_epoch: '' }
  let releaseOlder = () => {}
  const older = new Promise<void>(resolve => { releaseOlder = resolve })
  await page.route('**/api/v1/agent/runs/virtual-*/display', async route => {
    const index = Number(route.request().url().match(/virtual-(\d+)/)![1])
    requested.push(index)
    if (shortTail && index < count - 3) await older
    const runId = `virtual-${index}`
    const events: Record<string, unknown>[] = [
      { type: 'RUN_STARTED', threadId: 'bot-main', runId },
      { type: 'TEXT_MESSAGE_START', messageId: runId, role: 'assistant' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: runId, delta: shortTail && index >= count - 3 ? `简短回答 ${index}` : answer(index) },
      { type: 'TEXT_MESSAGE_END', messageId: runId },
    ]
    if (!shortTail) events.push(
      { type: 'TOOL_CALL_START', toolCallId: `tool-${index}`, toolCallName: 'read_file' },
      { type: 'TOOL_CALL_ARGS', toolCallId: `tool-${index}`, delta: '{"path":"history.txt"}' },
      { type: 'TOOL_CALL_END', toolCallId: `tool-${index}` },
      { type: 'TOOL_CALL_RESULT', messageId: `result-${index}`, toolCallId: `tool-${index}`, role: 'tool', content: '完整工具结果' },
    )
    if (index === 20) events.push({ type: 'ACTIVITY_SNAPSHOT', messageId: 'form', activityType: 'openui', content: {
      surface_id: 'form', run_id: runId, conversation_id: 'bot-main', version: 1, deleted: false, actions: ['确认'],
      program: 'root = Stack([form, tabs])\nform = Form("saved", [field], go)\nfield = TextField("value", "保留值")\ngo = Button("确认")\ntabs = Tabs([Tab("第一页", [Text("第一页内容")]), Tab("第二页", [Text("第二页内容")])])',
    } })
    if (index === 20) events.push({ type: 'ACTIVITY_SNAPSHOT', messageId: 'code-20', activityType: 'yzpt.code_change', content: {
      path: 'example.txt', diff: '--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-before\n+changed-line\n',
      content_hash: 'fixture', truncated: false, editable: false,
    } })
    events.push({ type: 'RUN_FINISHED', threadId: 'bot-main', runId })
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...binding,
      version: 1, run_id: runId, cursor: 100, events, complete: true }) })
  })
  await page.route('**/api/v1/agent/runs/virtual-*/agui?*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
  await page.route('**/api/v1/agent/sessions/bot-main/search?*', route => {
    const query = new URL(route.request().url()).searchParams.get('q') || ''
    const input = query.includes('补充'), code = query.includes('代码')
    const index = query.includes('表单') || input || code ? 20 : 2
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...binding, query, total: 1,
      matches: [{ run_id: `virtual-${index}`, block_id: input ? 'supplement' : code ? 'code-20' : '',
        kind: input ? 'input' : code ? 'code-change' : 'prompt', text: query, offset: 0 }] }) })
  })
  binding = await page.evaluate(async () => {
    const { useAgent } = await import('/src/stores/agent.ts' as string)
    const { useRuns } = await import('/src/stores/runs.ts' as string)
    await useAgent().refresh(); await useAgent().openConversation('')
    return { ...useRuns().homeBinding }
  })
  await page.evaluate(async ({ count, binding, shortTail }) => {
    const { useAgent } = await import('/src/stores/agent.ts' as string)
    const { useRuns } = await import('/src/stores/runs.ts' as string)
    const { homeScope } = await import('/src/api/client.ts' as string)
    const agent = useAgent(), runs = useRuns()
    runs.runs = Array.from({ length: count }, (_, index) => ({
      id: `virtual-${index}`, conversation_id: 'bot-main', prompt: `历史问题 ${index}`, status: 'completed',
      ...binding, created_at: '2026-12-01T00:00:00Z', context: {}, plan: {},
      answer_continuation: shortTail && index >= count - 3, web_mode: 'off', imported: true, archive_index: index,
    }))
    for (const run of runs.runs) homeScope.runs.add(run.id)
    runs.controls = [{ run_id: 'virtual-20', request_id: 'supplement', action: 'input',
      payload: { prompt: '长历史末尾的补充输入' }, status: 'consumed', outcome: 'superseded', received_at: '2026-12-01T00:00:01Z' }]
    if (agent.config) agent.config.configured = true
    await agent.openBot()
  }, { count, binding, shortTail })
  return { requested, releaseOlder, binding }
}
async function launch() {
  const directory = await mkdtemp(join(tmpdir(), 'yzpt-history-window-'))
  const app = await electron.launch({ args: [resolve('.')], env: { ...process.env,
    ELECTRON_RENDERER_URL: `http://127.0.0.1:${process.env.YZPT_E2E_PORT || 5173}`, YZPT_USER_DATA: directory } })
  const page = await workbenchWindow(app)
  await expect(page.locator('.conversation')).toBeVisible()
  return { app, page }
}
test('loads only the latest three, searches unloaded history and preserves recycled interaction state', async () => {
  const { app, page } = await launch()
  try {
    const { requested } = await fixture(page, 80)
    const scroller = page.locator('.messages'), rows = page.locator('.messages .turn[data-run]')
    await expect(rows).toHaveCount(3)
    await page.waitForTimeout(3000)
    expect(requested).toEqual([79, 78, 77])
    await page.getByRole('button', { name: '搜索对话', exact: true }).click()
    const query = page.getByRole('textbox', { name: '搜索对话', exact: true })
    await query.fill('定位表单')
    await page.getByRole('button', { name: '定位表单', exact: true }).click()
    const formTurn = page.locator('.turn[data-run="virtual-20"]')
    await expect(formTurn).toBeVisible()
    await expect.poll(() => requested.filter(index => index < 77).sort((a, b) => a - b)).toEqual([19, 20, 21])
    const field = formTurn.getByRole('textbox', { name: '保留值' })
    await field.fill('保留的表单值')
    await formTurn.getByRole('tab', { name: '第二页' }).click()
    await formTurn.locator('.spine-head').click()
    await formTurn.getByRole('button', { name: '编辑', exact: true }).click()
    await formTurn.getByRole('textbox', { name: '编辑', exact: true }).fill('保留的消息草稿')
    await page.locator('.jump-latest').click()
    await expect(formTurn).toHaveCount(0)
    expect(await rows.count()).toBeLessThanOrEqual(12)
    await page.getByRole('button', { name: '定位表单', exact: true }).click()
    await expect(field).toHaveValue('保留的表单值')
    await expect(formTurn.getByRole('tab', { name: '第二页' })).toHaveAttribute('aria-selected', 'true')
    await expect(formTurn.locator('.spine-head')).toHaveAttribute('aria-expanded', 'true')
    await expect(formTurn.getByRole('textbox', { name: '编辑', exact: true })).toHaveValue('保留的消息草稿')
    await query.fill('未加载的旧回答')
    await page.getByRole('button', { name: '未加载的旧回答', exact: true }).click()
    const oldTurn = page.locator('.turn[data-run="virtual-2"]')
    await expect(oldTurn).toBeVisible()
    await page.locator('.history-search-results').getByRole('button', { name: '复制回答', exact: true }).click()
    await expect.poll(async () => (await app.evaluate(({ clipboard }) => clipboard.readText())).replace(/\r\n/g, '\n')).toBe(answer(2))
    await scroller.focus(); await page.keyboard.press('Control+a')
    const paragraph = oldTurn.locator('.markdown-body p').first(), selectedText = await paragraph.textContent()
    await paragraph.evaluate(node => {
      const range = document.createRange(); range.selectNodeContents(node)
      window.getSelection()!.removeAllRanges(); window.getSelection()!.addRange(range)
    })
    await page.waitForTimeout(50); await page.keyboard.press('Control+c')
    await expect.poll(() => app.evaluate(({ clipboard }) => clipboard.readText())).toBe(selectedText)
    await scroller.evaluate(node => { node.scrollTop = node.scrollHeight })
    await page.waitForTimeout(100); await expect(oldTurn).toHaveCount(1)
    await page.evaluate(() => window.getSelection()?.removeAllRanges())
    await expect(oldTurn).toHaveCount(0)
    expect(await rows.count()).toBeLessThanOrEqual(12)
    expect(requested.length).toBeLessThan(20)
    await query.fill('定位补充输入')
    await page.getByRole('button', { name: '定位补充输入', exact: true }).click()
    const supplemental = page.locator('[data-input="supplement"]')
    await expect(supplemental).toHaveClass(/history-search-focus/)
    expect(await supplemental.evaluate(node => {
      const box = node.getBoundingClientRect(), viewport = document.querySelector('.messages')!.getBoundingClientRect()
      return box.bottom > viewport.top && box.top < viewport.bottom
    })).toBe(true)
    await query.fill('定位代码')
    await page.getByRole('button', { name: '定位代码', exact: true }).click()
    await expect(formTurn.locator('[data-block="code-20"]')).toHaveClass(/history-search-focus/)
    await expect(formTurn.locator('[data-block="code-20"]')).toContainText('changed-line')
  } finally { await app.close() }
})
test('an upward wheel loads older history when the short tail cannot scroll and preserves its anchor', async () => {
  const { app, page } = await launch()
  let releaseOlder = () => {}
  try {
    const data = await fixture(page, 9, true); releaseOlder = data.releaseOlder
    const scroller = page.locator('.messages')
    await expect(page.locator('.messages .turn[data-run]')).toHaveCount(3)
    await page.waitForTimeout(3000); expect(data.requested).toEqual([8, 7, 6])
    const paragraph = page.getByText('简短回答 7', { exact: true })
    const top = await paragraph.evaluate(node => node.getBoundingClientRect().top)
    expect(await scroller.evaluate(node => node.scrollHeight - node.clientHeight)).toBeLessThanOrEqual(1)
    await scroller.hover(); await page.mouse.wheel(0, -120)
    await expect.poll(() => data.requested.filter(index => index < 6).length).toBe(2)
    releaseOlder(); await expect.poll(() => data.requested.length).toBe(9)
    await expect.poll(() => paragraph.evaluate((node, top) => Math.abs(node.getBoundingClientRect().top - top), top)).toBeLessThan(4)
    expect(await page.locator('.virtual-history-row').count()).toBeLessThanOrEqual(12)
    await page.locator('.jump-latest').click()
    await expect.poll(() => scroller.evaluate(node => node.scrollHeight - node.scrollTop - node.clientHeight)).toBeLessThan(2)
  } finally { releaseOlder(); await app.close() }
})
test('conversation search respects editor shortcuts and an active dialog', async () => {
  const { app, page } = await launch()
  try {
    await fixture(page, 3)
    await expect(page.locator('.messages .turn[data-run]')).toHaveCount(3)
    await page.evaluate(async vuePath => {
      const { createApp } = await import(vuePath)
      const { default: CodeEditor } = await import('/src/agentic/CodeEditor.vue' as string)
      const host = document.createElement('div'); host.id = 'shortcut-editor'
      host.style.cssText = 'position:fixed;left:300px;top:180px;width:500px;z-index:100'
      document.body.append(host)
      createApp(CodeEditor, { modelValue: 'native editor find', label: '快捷键编辑器' }).mount(host)
    }, `/node_modules/${process.env.YZPT_E2E_PORT ? `.vite-e2e-${process.env.YZPT_E2E_PORT}` : '.vite'}/deps/vue.js`)
    await page.getByRole('textbox', { name: '快捷键编辑器' }).click()
    await page.keyboard.press('Control+f')
    await expect(page.locator('#shortcut-editor .cm-search')).toBeVisible()
    await expect(page.locator('.history-search-popover')).toHaveCount(0)
    await page.evaluate(() => {
      document.querySelector('#shortcut-editor')?.remove()
      const modal = document.createElement('div'); modal.id = 'shortcut-dialog'; modal.setAttribute('role', 'dialog')
      modal.style.cssText = 'position:fixed;left:300px;top:200px;width:300px;height:100px;z-index:100'; modal.tabIndex = 0
      document.body.append(modal); modal.focus()
    })
    await page.keyboard.press('Control+f')
    await expect(page.locator('.history-search-popover')).toHaveCount(0)
    await page.evaluate(() => document.querySelector('#shortcut-dialog')?.remove())
    await page.locator('.messages').focus(); await page.keyboard.press('Control+f')
    await expect(page.getByRole('textbox', { name: '搜索对话', exact: true })).toBeFocused()
  } finally { await app.close() }
})

test('task panel batches long histories and refreshes only changed runs', async () => {
  const { app, page } = await launch()
  try {
    const { binding } = await fixture(page, 250)
    const batches: { run_ids: string[]; versions: Record<string, string> }[] = []
    await page.route('**/api/v1/agent/tasks/batch', route => {
      const body = route.request().postDataJSON(); batches.push(body)
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...binding,
        runs: body.run_ids.map((id: string) => ({ run_id: id, version: 'v1', changed: !body.versions?.[id], tasks: body.versions?.[id] ? null : [] })) }) })
    })
    await page.evaluate(async () => (await import('/src/agentic/workspace.ts' as string)).useAgentic().show('progress'))
    await expect.poll(() => batches.length).toBe(3)
    expect(batches.map(batch => batch.run_ids.length)).toEqual([100, 100, 50])
    await page.evaluate(async () => {
      const { useRuns } = await import('/src/stores/runs.ts' as string)
      const { useAgent } = await import('/src/stores/agent.ts' as string)
      useRuns().taskRevisions.set('virtual-2', 1)
      for (let index = 0; index < 20; index++) useAgent().transcriptRevision++
    })
    await expect.poll(() => batches.length).toBe(4)
    expect(batches[3]).toEqual({ run_ids: ['virtual-2'], versions: { 'virtual-2': 'v1' } })
    await page.waitForTimeout(1500); expect(batches).toHaveLength(4)
    expect(await page.locator('.messages .turn[data-run]').count()).toBe(3)
  } finally { await app.close() }
})
