import { createPinia, setActivePinia } from 'pinia'
import { nextTick, watch } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAgent } from '../../src/stores/agent'
import { useRuns } from '../../src/stores/runs'
import type { AgentRun } from '../../src/stores/agent'

const requests = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), fetch: vi.fn() }))
vi.mock('../../src/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../src/api/client')>()),
  api: () => ({ GET: requests.get, POST: requests.post }),
  authorizedFetch: requests.fetch,
  eventStream: vi.fn(async () => {}),
  unwrap: (value: { data: unknown }) => value.data,
}))
const run: AgentRun = {
  id: 'active-run',
  conversation_id: 'session',
  prompt: '读取观测',
  status: 'running',
  workspace_id: 'workspace',
  workspace_epoch: 'epoch',
  created_at: '2026-11-16T00:00:00Z',
  context: {},
  plan: {},
  answer_continuation: false,
  web_mode: 'off',
  imported: false,
  archive_index: 0,
}
let agent: ReturnType<typeof useAgent>
beforeEach(async () => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  agent = useAgent()
  useRuns().runs = [{ ...run }]
  const session = { id: run.conversation_id, title: '观测', created_at: run.created_at, updated_at: run.created_at, pinned: false }
  useRuns().sessionRecords = [session]
  requests.fetch.mockImplementation((_path: string, { signal }: { signal: AbortSignal }) =>
    new Promise<Response>((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    }),
  )
  requests.get.mockImplementation(async (path: string, options: { params?: { path?: { run_id: string } } }) => {
    if (path.endsWith('/display')) return { data: { version: 1, workspace_id: 'workspace', workspace_epoch: 'epoch',
      run_id: options.params?.path?.run_id, cursor: 0, events: [], complete: false } }
    if (path.endsWith('/runs/{run_id}')) return { data: { ...run } }
    if (path.endsWith('/profiles')) return { data: { active: { configured: true }, available_models: [] } }
    if (path.endsWith('/sessions')) return { data: [session] }
    return { data: {
      workspace_id: 'workspace',
      workspace_epoch: 'epoch',
      cursor: 1,
      runs: [{ ...run }],
      jobs: [],
      controls: [],
      artifacts: [],
      sessions: [session],
    } }
  })
  await agent.openConversation(run.conversation_id)
  await nextTick()
  requests.fetch.mockClear()
})
afterEach(async () => {
  await agent.reset()
  agent.$dispose()
  useRuns().$dispose()
})

it('queues the newest visible history first without dropping older turns', async () => {
  await agent.openConversation('')
  useRuns().runs = [0, 1, 2].map((index) => ({
    ...run, id: `history-${index}`, status: 'completed', created_at: `2026-11-16T00:00:0${index}Z`,
  }))
  requests.fetch.mockClear()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  expect(requests.fetch.mock.calls.map(([path]) => path)).toEqual([
    '/api/v1/agent/runs/history-2/agui?after=0',
    '/api/v1/agent/runs/history-1/agui?after=0',
  ])
  expect(agent.turns.map((turn) => turn.id)).toEqual(['history-0', 'history-1', 'history-2'])
})

function history(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    ...run, id: `history-${index}`, status: 'completed' as const,
    created_at: `2026-11-16T00:00:0${index}Z`,
  }))
}

function gatedHistory() {
  const pending = new Map<string, (response: Response) => void>()
  requests.fetch.mockImplementation((path: string) => new Promise<Response>(resolve => {
    pending.set(path.split('/')[5], resolve)
  }))
  const finish = (id: string) => pending.get(id)?.(new Response(
    `id: 1\ndata: ${JSON.stringify({ type: 'RUN_FINISHED', threadId: 'session', runId: id })}\n\n`,
  ))
  return { pending, finish }
}

it('requests only the tail until an explicit older-history request', async () => {
  await agent.openConversation('')
  useRuns().runs = history(5)
  const gate = gatedHistory()
  requests.fetch.mockClear()
  await agent.openConversation('session')
  expect(agent.visibleTurns.map(turn => turn.id)).toEqual(['history-2', 'history-3', 'history-4'])
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  expect([...gate.pending.keys()]).toEqual(['history-4', 'history-3'])
  gate.finish('history-4')
  await vi.waitFor(() => expect(gate.pending.has('history-2')).toBe(true))
  gate.finish('history-3')
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(requests.fetch).toHaveBeenCalledTimes(3)
  expect(gate.pending.has('history-1')).toBe(false)
  gate.finish('history-2')
  await new Promise(resolve => setTimeout(resolve, 40))
  expect(gate.pending.has('history-1')).toBe(false)
  expect(agent.visibleTurns.map(turn => turn.id)).toEqual(['history-2', 'history-3', 'history-4'])
  agent.loadOlderHistory()
  await vi.waitFor(() => expect(gate.pending.has('history-1')).toBe(true))
  gate.finish('history-1')
  await vi.waitFor(() => expect(agent.visibleTurns.map(turn => turn.id)).toEqual([
    'history-0', 'history-1', 'history-2', 'history-3', 'history-4',
  ]))
  expect(agent.turns).toHaveLength(5)
})

it('clears old scope synchronously before a mounted quick-chat subscription can restart it', async () => {
  await agent.openConversation('')
  useRuns().runs = [{ ...run, id: 'old-bot', conversation_id: 'bot-main' }]
  const stop = watch(() => agent.followingRevision, () => {
    for (const item of agent.botTurns) agent.follow(item.id)
  })
  requests.fetch.mockClear()
  await agent.reset()
  await nextTick()
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(requests.fetch).not.toHaveBeenCalled()
  expect(agent.botTurns).toEqual([])
  stop()
})

it('lets waiting jobs and active runs bypass occupied history slots', async () => {
  await agent.openConversation('')
  useRuns().runs = [...history(5), { ...run, id: 'live-job', status: 'waiting_job' }]
  gatedHistory()
  requests.fetch.mockClear()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(3))
  expect(requests.fetch.mock.calls.map(([path]) => path)).toContain('/api/v1/agent/runs/live-job/agui?after=0')
  useRuns().upsert({ ...history(5)[4], status: 'running' })
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(4))
  expect(requests.fetch.mock.calls.map(([path]) => path)).toContain('/api/v1/agent/runs/history-2/agui?after=0')
})

it('invalidates queued history on new task and ignores late completion from the old view', async () => {
  await agent.openConversation('')
  useRuns().runs = history(5)
  const gate = gatedHistory()
  requests.fetch.mockClear()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  await agent.newTask()
  agent.streamError = new Error('new view')
  gate.finish('history-4')
  gate.finish('history-3')
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(requests.fetch).toHaveBeenCalledTimes(2)
  expect(agent.streamError?.message).toBe('new view')
  expect(agent.visibleTurns).toEqual([])
})

it('drops queued and in-flight display replay from a replaced branch without losing its predecessor', async () => {
  await agent.openConversation('')
  useRuns().runs = history(5)
  const gate = gatedHistory()
  requests.fetch.mockClear()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  useRuns().upsert({ ...run, id: 'replacement', replaces_run_id: 'history-1', created_at: '2026-11-16T00:00:06Z' })
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(4))
  expect(agent.turns.map(turn => turn.id)).toEqual(['history-0', 'replacement'])
  expect(requests.fetch.mock.calls.map(([path]) => path)).not.toContain('/api/v1/agent/runs/history-2/agui?after=0')
  gate.finish('history-4')
  gate.finish('history-3')
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(agent.visibleTurns.map(turn => turn.id)).toEqual(['history-0', 'replacement'])
  expect(requests.fetch).toHaveBeenCalledTimes(4)
})

it('reconnects cached terminal history from its cursor within the same concurrency limit', async () => {
  await agent.openConversation('')
  useRuns().runs = history(5)
  for (const item of useRuns().runs) {
    const value = agent.transcript(item.id)
    value.status = 'finished'
    value.cursor = 42
  }
  gatedHistory()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  requests.fetch.mockClear()
  await agent.reconnect()
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(2))
  expect(requests.fetch.mock.calls.map(([path]) => path)).toEqual([
    '/api/v1/agent/runs/history-4/agui?after=42', '/api/v1/agent/runs/history-3/agui?after=42',
  ])
  expect(agent.visibleTurns).toHaveLength(3)
  expect(agent.streaming).toBe(false)
})

it('restores one compact prefix before following from its durable cursor', async () => {
  await agent.openConversation('')
  useRuns().runs = history(1)
  requests.get.mockResolvedValue({ data: { version: 1, workspace_id: 'workspace', workspace_epoch: 'epoch',
    run_id: 'history-0', cursor: 100, complete: true, events: [
      { type: 'RUN_STARTED', threadId: 'session', runId: 'history-0' },
      { type: 'TEXT_MESSAGE_START', messageId: 'answer', role: 'assistant' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'answer', delta: '完整历史' },
      { type: 'TEXT_MESSAGE_END', messageId: 'answer' },
      { type: 'RUN_FINISHED', threadId: 'session', runId: 'history-0' },
    ] } })
  requests.fetch.mockResolvedValue(new Response('id: 101\ndata: {"type":"TEXT_MESSAGE_CONTENT","messageId":"answer","delta":"补丁"}\n\n'))
  await agent.openConversation('session')
  await vi.waitFor(() => expect(agent.transcript('history-0').cursor).toBe(101))
  expect(requests.fetch).toHaveBeenLastCalledWith('/api/v1/agent/runs/history-0/agui?after=100', expect.anything())
  expect(agent.transcript('history-0').blocks[0]).toMatchObject({ text: '完整历史补丁' })
})

it('does not apply a delayed snapshot after switching the display scope', async () => {
  await agent.openConversation('')
  useRuns().runs = history(1)
  let finish!: (value: unknown) => void
  requests.get.mockReturnValue(new Promise(resolve => { finish = resolve }))
  requests.fetch.mockClear()
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.get).toHaveBeenCalledWith('/api/v1/agent/runs/{run_id}/display', expect.anything()))
  await agent.openConversation('elsewhere')
  agent.streamError = new Error('current view')
  finish({ data: { version: 1, workspace_id: 'workspace', workspace_epoch: 'epoch', run_id: 'history-0',
    cursor: 99, complete: true, events: [{ type: 'TEXT_MESSAGE_START', messageId: 'stale', role: 'assistant' }] } })
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(agent.transcript('history-0').cursor).toBe(0)
  expect(agent.transcript('history-0').blocks).toEqual([])
  expect(requests.fetch).not.toHaveBeenCalled()
  expect(agent.streamError?.message).toBe('current view')
})

it('rechecks explicitly revealed cached history once per display generation', async () => {
  await agent.openConversation('')
  useRuns().runs = history(8)
  for (const run of useRuns().runs) Object.assign(agent.transcript(run.id), { status: 'finished', cursor: 42 })
  requests.fetch.mockImplementation(async () => new Response(''))
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(3))
  agent.revealHistory('history-0')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(5))
  agent.requestHistory(['history-0', 'history-1'])
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(requests.fetch).toHaveBeenCalledTimes(5)
  await agent.openConversation('')
  await agent.openConversation('session')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(8))
  agent.revealHistory('history-0')
  await vi.waitFor(() => expect(requests.fetch).toHaveBeenCalledTimes(10))
})

it('does not replace the clipboard when a copy is cancelled by an A to B to A navigation', async () => {
  await agent.openConversation('')
  useRuns().runs = history(2)
  for (const item of useRuns().runs) Object.assign(agent.transcript(item.id), { status: 'finished', cursor: 42 })
  await agent.openConversation('session')
  const writeText = vi.fn()
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  const pending: (() => void)[] = []
  requests.get.mockImplementation((_path: string, options: { signal: AbortSignal }) => new Promise((_resolve, reject) => {
    options.signal.addEventListener('abort', () => pending.push(() => reject(options.signal.reason)), { once: true })
  }))
  try {
    const copy = agent.copyConversation()
    await agent.openConversation('elsewhere')
    await agent.openConversation('session')
    for (const reject of pending) reject()
    await copy
    expect(writeText).not.toHaveBeenCalled()
  } finally { vi.unstubAllGlobals() }
})

it('does not overwrite a newer native copy with a delayed full-history copy', async () => {
  await agent.openConversation('')
  useRuns().runs = history(1)
  Object.assign(agent.transcript('history-0'), { status: 'finished', cursor: 42 })
  await agent.openConversation('session')
  const writeText = vi.fn()
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  let finish!: (value: unknown) => void
  requests.get.mockReturnValue(new Promise(resolve => { finish = resolve }))
  try {
    const copy = agent.copyConversation()
    agent.cancelHistoryCopy()
    finish({ data: { version: 1, workspace_id: 'workspace', workspace_epoch: 'epoch', run_id: 'history-0', cursor: 42, events: [], complete: true } })
    await copy
    expect(writeText).not.toHaveBeenCalled()
  } finally { vi.unstubAllGlobals() }
})

it('sends an active correction to the existing Run without creating or reconnecting a model stream', async () => {
  requests.post.mockResolvedValue({ data: { ...run } })
  await agent.submit('检查传感器信息')
  expect(requests.post).toHaveBeenCalledOnce()
  expect(requests.post.mock.calls[0][0]).toBe('/api/v1/agent/runs/{run_id}/inputs')
  expect(requests.post.mock.calls[0][1]).toMatchObject({
    params: { path: { run_id: run.id } },
    body: { prompt: '检查传感器信息' },
  })
  expect(requests.fetch).not.toHaveBeenCalled()
  expect(agent.selectedId).toBe(run.id)
})

it('retries an unacknowledged input with the same request ID', async () => {
  requests.post
    .mockRejectedValueOnce(new TypeError('response lost'))
    .mockResolvedValue({ data: { ...run } })
  await expect(agent.submit('检查传感器信息')).rejects.toThrow('response lost')
  await agent.submit('检查传感器信息')
  expect(requests.post.mock.calls[0][1].body.request_id).toBeTruthy()
  expect(requests.post.mock.calls[1][1].body.request_id).toBe(
    requests.post.mock.calls[0][1].body.request_id,
  )
  expect(requests.fetch).not.toHaveBeenCalled()
})

it('sends a recommendation as a new turn after failure and keeps unsent references', async () => {
  useRuns().upsert({ ...run, status: 'failed' })
  agent.references = [{ type: 'observation', id: 'draft-only', label: '草稿引用', detail: '' }]
  agent.attachments = [{
    id: 'file', name: '观测.txt', kind: 'text', media_type: 'text/plain', size_bytes: 5,
    storage: 'copied', summary: '', origin: 'user', created_at: run.created_at,
  }]
  requests.post.mockResolvedValue({ data: { ...run, id: 'next-run' } })
  await Promise.all([agent.submit('核对输入', undefined, 'recommendation'),
    agent.submit('核对输入', undefined, 'recommendation')])
  expect(requests.post).toHaveBeenCalledOnce()
  expect(requests.post.mock.calls[0]).toMatchObject(['/api/v1/agent/runs', {
    body: { conversation_id: 'session', references: [], attachment_ids: [] },
  }])
  expect(agent.references[0].id).toBe('draft-only')
  expect(agent.attachments[0].id).toBe('file')
})

it('submits an edited recommendation with the chosen references in a new turn', async () => {
  useRuns().upsert({ ...run, status: 'failed' })
  agent.references = [{ type: 'observation', id: 'chosen', label: '指定观测', detail: '' }]
  requests.post.mockResolvedValue({ data: { ...run, id: 'next-run' } })
  await agent.submit('检查指定观测', undefined, 'editedRecommendation')
  expect(requests.post.mock.calls[0]).toMatchObject(['/api/v1/agent/runs', {
    body: { references: [{ type: 'observation', id: 'chosen' }] },
  }])
})
