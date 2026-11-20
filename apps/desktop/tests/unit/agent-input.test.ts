import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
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
  requests.get.mockImplementation(async (path: string) => {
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
