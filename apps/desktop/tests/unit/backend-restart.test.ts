import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BackendRestartSignal } from '../../src/stores/backendRestart'

const state = vi.hoisted(() => ({
  workbench: undefined as unknown as Record<string, any>,
  mode: undefined as unknown as Record<string, any>,
  panel: undefined as unknown as Record<string, any>,
  agent: undefined as unknown as Record<string, any>,
  runs: undefined as unknown as Record<string, any>,
}))
vi.mock('../../src/stores/workbench', () => ({ useWorkbench: () => state.workbench }))
vi.mock('../../src/stores/mode', () => ({ useWorkbenchMode: () => state.mode }))
vi.mock('../../src/agentic/workspace', () => ({ useAgentic: () => state.panel }))
vi.mock('../../src/stores/agent', () => ({ useAgent: () => state.agent }))
vi.mock('../../src/stores/runs', () => ({ useRuns: () => state.runs }))
vi.mock('../../src/stores/repairs', () => ({
  useRepairs: () => ({ active: undefined }),
  repairActive: () => false,
}))

const { useBackendRestart } = await import('../../src/stores/backendRestart')
const { isRestartNoise, setRestartQuiet } = await import('../../src/shell/restartQuiet')

const offline = () => new Error('后端未连接')
const signal = (patch: Partial<BackendRestartSignal>): BackendRestartSignal => ({
  id: '01M7W82W02NDSGR5TJDHHZ6VY8', state: 'down', startedAt: Date.now(), updatedAt: Date.now(), ...patch,
})

beforeEach(() => {
  setActivePinia(createPinia())
  setRestartQuiet({ offlineUntil: 0, draining: false })
  vi.stubGlobal('HTMLElement', class {})
  vi.stubGlobal('document', { querySelector: () => null, activeElement: null, body: {} })
  vi.stubGlobal('requestAnimationFrame', (callback: () => void) => setTimeout(callback, 0))
  vi.stubGlobal('window', {})
  state.runs = reactive({ recommendationRevision: 0, runs: [{ id: 'r1', conversation_id: 'c1' }] })
  state.workbench = reactive({
    connected: true,
    workspace: { path: 'C:/中文 项目', project: { name: '修订测试项目' } },
    workspaceLoadError: null as null | { name: string; message: string },
    tableDocument: null,
    focusedJobId: '',
    selectedIds: [] as string[],
    collection: { features: [] },
    // A reconnect re-reads the workspace, which drops view-local state like a project switch.
    initialize: vi.fn(async () => {
      state.workbench.connected = true
      state.panel.tab = 'projects'
      state.agent.conversationId = ''
      state.runs.recommendationRevision++
    }),
  })
  state.mode = reactive({ mode: 'agentic', libraryOpen: false, modelopsOpen: true, narrowTab: 'conversation', change: vi.fn() })
  state.panel = reactive({ tab: 'files', panelOpen: true, panelMaximized: false, document: 'map', selectedTask: null })
  state.agent = reactive({
    conversationId: 'c1',
    selectedId: 'r1',
    streamError: null as Error | null,
    turns: [{ id: 'r1' }],
    openConversation: vi.fn(async (id: string) => {
      state.agent.conversationId = id
    }),
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('planned backend restart', () => {
  it('keeps expected failures quiet and leaves unplanned ones alone', () => {
    const restart = useBackendRestart()
    expect(restart.backendChanged(false)).toBe(false)
    expect(isRestartNoise(offline())).toBe(false)
    restart.receive(signal({}))
    expect(restart.stage).toBe('down')
    expect(restart.covering).toBe(true)
    expect(state.workbench.connected).toBe(false)
    expect(isRestartNoise(offline())).toBe(true)
    expect(isRestartNoise('后端未连接')).toBe(true)
    expect(isRestartNoise(Object.assign(new Error('Harness 正在自进化，请稍后重试'), { code: 'repair_draining' }))).toBe(true)
    expect(isRestartNoise(new Error('路径授权失败'))).toBe(false)
    expect(restart.backendChanged(false)).toBe(true)
  })

  it('reconnects once and restores the views the reconnect reset', async () => {
    const restart = useBackendRestart()
    restart.receive(signal({}))
    state.agent.streamError = offline()
    restart.receive(signal({ state: 'up', outcome: 'applied' }))
    expect(restart.backendChanged(true)).toBe(true)
    await vi.waitFor(() => expect(restart.stage).toBe('idle'))
    expect(state.workbench.initialize).toHaveBeenCalledTimes(1)
    expect(state.panel.tab).toBe('files')
    expect(state.agent.openConversation).toHaveBeenCalledWith('c1')
    expect(state.agent.selectedId).toBe('r1')
    expect(state.mode.modelopsOpen).toBe(true)
    expect(state.agent.streamError).toBeNull()
    // Requests that were already in flight may still fail just after the overlay lifts.
    expect(isRestartNoise(offline())).toBe(true)
  })

  it('shows a rolled-back revision until the user returns to the workspace', async () => {
    const restart = useBackendRestart()
    restart.receive(signal({}))
    restart.receive(signal({ state: 'up', outcome: 'rolled_back', message: 'test failed' }))
    await vi.waitFor(() => expect(restart.stage).toBe('result'))
    expect(restart.outcome).toBe('rolled_back')
    expect(state.panel.tab).toBe('files')
    restart.dismiss()
    expect(restart.stage).toBe('idle')
  })

  it('fails visibly when the backend does not come back, and can retry', async () => {
    const restart = useBackendRestart()
    restart.receive(signal({}))
    restart.receive(signal({ state: 'failed', message: 'rollback failed' }))
    expect(restart.stage).toBe('failed')
    expect(restart.failure).toBe('backend')
    expect(isRestartNoise(offline())).toBe(false)
    restart.retry()
    await vi.waitFor(() => expect(restart.stage).toBe('idle'))
    expect(state.workbench.initialize).toHaveBeenCalledTimes(1)
  })

  it('stops retrying a reconnect that keeps failing', async () => {
    vi.useFakeTimers()
    state.workbench.initialize.mockImplementation(async () => {
      state.workbench.connected = false
      state.workbench.workspaceLoadError = { name: '', message: '后端未连接' }
    })
    const restart = useBackendRestart()
    restart.receive(signal({}))
    restart.receive(signal({ state: 'up', outcome: 'applied' }))
    await vi.advanceTimersByTimeAsync(10_000)
    expect(restart.stage).toBe('failed')
    expect(restart.failure).toBe('reconnect')
    expect(state.workbench.initialize).toHaveBeenCalledTimes(4)
    restart.dismiss()
    expect(restart.covering).toBe(false)
    expect(isRestartNoise(offline())).toBe(false)
  })

  it('gives up waiting when the supervisor never reports back', async () => {
    vi.useFakeTimers()
    const restart = useBackendRestart()
    restart.receive(signal({}))
    await vi.advanceTimersByTimeAsync(13 * 60_000)
    expect(restart.stage).toBe('failed')
    expect(restart.failure).toBe('timeout')
  })
})
