import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  workbench: { workspace: { path: '' }, observationId: '', jobs: [], syncSavedPlots: vi.fn() },
  eventStream: vi.fn(async () => undefined),
  homeScope: { runs: new Set<string>(), sessions: new Set<string>() },
  modelopsScope: { runs: new Set<string>(), sessions: new Set<string>() },
}))
vi.mock('../../src/stores/workbench', () => ({ useWorkbench: () => mocks.workbench }))
vi.mock('../../src/stores/bot', () => ({ useBot: () => ({
  refreshOverview: async () => undefined,
  loadDelegations: async () => undefined,
  loadSchedules: async () => undefined,
}) }))
vi.mock('../../src/api/client', () => ({
  BOT_MAIN_SESSION_ID: 'bot-main', SCOPE_HEADER: 'X-Agent-Scope',
  homeScope: mocks.homeScope, modelopsScope: mocks.modelopsScope,
  eventStream: mocks.eventStream,
  unwrap: (value: { data: unknown }) => value.data,
  api: () => ({ GET: async (_path: string, options?: { headers?: Record<string, string> }) => {
    const scope = options?.headers?.['X-Agent-Scope'] ?? (mocks.workbench.workspace.path ? 'project' : 'home')
    return { data: { workspace_id: scope, workspace_epoch: scope + '-epoch', cursor: 42,
      runs: [], sessions: [], jobs: [], artifacts: [], controls: [] } }
  } }),
}))
import { useRuns } from '../../src/stores/runs'

describe('run snapshot event scope', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    mocks.eventStream.mockClear()
    mocks.homeScope.runs.clear()
    mocks.homeScope.sessions.clear()
    mocks.modelopsScope.runs.clear()
    mocks.modelopsScope.sessions.clear()
  })

  it.each(['', 'project'])('subscribes to the workspace whose epoch was snapshotted (%s)', async (path) => {
    mocks.workbench.workspace.path = path
    const store = useRuns()
    await store.start()
    const own = mocks.eventStream.mock.calls.at(-1) as unknown as unknown[]
    expect(own[2]).toBe('42')
    expect(own[3]).toBe(`/api/v1/events?workspace_epoch=${path ? 'project' : 'home'}-epoch`)
    expect(own[4]).toBe(path ? undefined : 'home')
    store.stop()
  })
  it('invalidates task pages of terminal parents and continuation predecessors on child events', async () => {
    mocks.workbench.workspace.path = ''
    const store = useRuns()
    await store.start()
    store.runs = [
      { id: 'root', status: 'completed', continuation_run_id: 'successor' },
      { id: 'successor', status: 'completed' },
      { id: 'child', status: 'completed', parent_run_id: 'successor' },
    ] as never
    const callback = (mocks.eventStream.mock.calls.at(-1) as unknown as [(event: unknown) => void])[0]
    callback({ id: '43', event: 'tool.finished', data: { workspace_id: 'home', run_id: 'child', toolCallId: 'late' } })
    expect([...store.taskRevisions.entries()]).toEqual([['child', 1], ['successor', 1], ['root', 1]])
    store.stop()
    expect(store.taskRevisions.size).toBe(0)
  })
})
