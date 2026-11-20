import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Backend } from '../../electron/main/backend'

const mocks = vi.hoisted(() => ({ execute: vi.fn(), spawn: vi.fn(), exists: vi.fn(() => true) }))
vi.mock('electron', () => ({
  app: { isPackaged: false, getAppPath: () => '/repo/apps/desktop', getPath: () => '/app-data' },
}))
vi.mock('electron-log/main', () => ({ default: { warn: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('node:fs', async (original) => ({
  ...await original<typeof import('node:fs')>(), existsSync: mocks.exists,
}))
vi.mock('node:child_process', () => ({ execFile: mocks.execute, spawn: mocks.spawn }))

const repairId = '01M7W82W02NDSGR5TJDHHZ6VY8'
const workspace = 'C:/中文 项目'

class FakeBackend extends EventEmitter {
  readonly stdout = new PassThrough()
  readonly stderr = new PassThrough()
  readonly signalCode = null
  exitCode: number | null = null

  constructor(readonly pid: number, readonly env: NodeJS.ProcessEnv) {
    super()
    queueMicrotask(() => this.stdout.write(`YZPT_READY_PORT=${pid}\n`))
  }

  finish(code = 0) {
    this.exitCode = code
    this.emit('exit', code)
  }
}

function harness({ pending = '', verifyFails = false, wrongWorkspace = false } = {}) {
  const calls: string[] = []
  const processes: FakeBackend[] = []
  const stateChanges: boolean[] = []
  let tries = 0

  mocks.execute.mockImplementation((_, args: string[], _options, callback) => {
    const action = args[1]
    calls.push(action)
    const stdout = action === 'pending' ? pending : ''
    if (action === 'pending') pending = ''
    queueMicrotask(() => callback(action === 'verify' && verifyFails ? new Error('test failed') : null, { stdout }))
  })
  mocks.spawn.mockImplementation((_, _args, options: { env: NodeJS.ProcessEnv }) => {
    const reused = processes.length > 0
    calls.push(options.env.YZPT_REPAIR_VERIFY ? 'candidate' : reused ? 'restore' : 'initial')
    const process = new FakeBackend(41000 + processes.length, options.env)
    processes.push(process)
    return process
  })

  vi.stubGlobal('fetch', vi.fn(async (resource: string, init?: RequestInit) => {
    const url = new URL(resource)
    const backend = processes.find((process) => process.pid === Number(url.port))!
    const headers = new Headers(init?.headers)
    expect(headers.get('Authorization')).toBe(`Bearer ${backend.env.YZPT_TOKEN}`)
    if (url.pathname === '/health') {
      const repair_id = backend.env.YZPT_REPAIR_VERIFY
      return Response.json({ status: 'ready', workspace: repair_id && wrongWorkspace ? null : workspace, repair_id })
    }
    expect(headers.get('X-Desktop-Key')).toBe(backend.env.YZPT_DESKTOP_KEY)
    if (url.pathname === '/shutdown') {
      calls.push('shutdown')
      backend.finish()
      return Response.json({ stopping: true })
    }
    if (url.pathname === `/internal/backend-maintenance/${repairId}/prepare`) {
      calls.push('prepare')
      if (tries++ === 0) return new Response(null, { status: 409 })
      return Response.json({ workspace_path: workspace })
    }
    if (url.pathname === `/internal/backend-maintenance/${repairId}/release`) {
      calls.push('release')
      return Response.json({ released: true })
    }
    throw new Error(`Unexpected route ${url.pathname}`)
  }))

  const backend = new Backend()
  backend.onChange = (ready) => stateChanges.push(ready)
  return { backend, calls, processes, stateChanges }
}

describe('managed backend maintenance', () => {
  beforeEach(() => vi.clearAllMocks())
  afterEach(() => vi.unstubAllGlobals())

  it('drains active work and exposes the candidate only after commit', async () => {
    const { backend, calls, processes, stateChanges } = harness()
    await backend.start()
    const initial = backend.credentials
    processes[0].stdout.write(`YZPT_MAINTENANCE_REQUEST=../escape\nYZPT_MAINTENANCE_REQUEST=${repairId}\n`)
    await vi.waitFor(() => expect(stateChanges).toEqual([false, true]))
    expect(calls).toEqual([
      'recover', 'initial', 'pending', 'prepare', 'prepare', 'shutdown', 'apply', 'verify',
      'candidate', 'release', 'commit', 'pending',
    ])
    expect(backend.credentials.token).not.toBe(initial.token)
    expect(processes[1].env.YZPT_REPAIR_VERIFY).toBe(repairId)
    await backend.stop()
  })

  it('finds an existing request after startup and rolls back failed verification', async () => {
    const { backend, calls, processes, stateChanges } = harness({ pending: `${repairId}\n`, verifyFails: true })
    await backend.start()
    await vi.waitFor(() => expect(stateChanges).toEqual([false, true]))
    expect(calls.slice(-5)).toEqual(['apply', 'verify', 'rollback', 'restore', 'pending'])
    expect(calls).not.toContain('commit')
    expect(processes[1].env.YZPT_REPAIR_VERIFY).toBeUndefined()
    await backend.stop()
  })

  it('stops a healthy candidate before rollback if it did not reopen the project', async () => {
    const { backend, calls, stateChanges } = harness({ pending: `${repairId}\n`, wrongWorkspace: true })
    await backend.start()
    await vi.waitFor(() => expect(stateChanges).toEqual([false, true]))
    expect(calls.slice(-5)).toEqual(['candidate', 'shutdown', 'rollback', 'restore', 'pending'])
    expect(calls).not.toContain('commit')
    await backend.stop()
  })
})
