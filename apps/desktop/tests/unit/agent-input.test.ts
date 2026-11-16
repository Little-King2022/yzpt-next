import { createPinia, setActivePinia } from 'pinia'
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
}
let agent: ReturnType<typeof useAgent>
beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  agent = useAgent()
  useRuns().runs = [{ ...run }]
  agent.selectedId = run.id
  requests.get.mockImplementation((path: string) =>
    Promise.resolve({
      data: path.endsWith('/config')
        ? { configured: true }
        : {
            workspace_id: 'workspace',
            workspace_epoch: 'epoch',
            cursor: 1,
            runs: [{ ...run }],
            jobs: [],
            controls: [],
            artifacts: [],
            sessions: [],
          },
    }),
  )
})
afterEach(() => {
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
