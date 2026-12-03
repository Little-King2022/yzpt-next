import { describe, expect, it, vi } from 'vitest'
import { createSharedEventStreams, type WorkspaceEvent } from '../../src/api/sharedEventStreams'

function setup() {
  const connections: { emit: (event: WorkspaceEvent) => void; signal: AbortSignal; cursor: string; path: string; scope?: string }[] = []
  const subscribe = createSharedEventStreams(async (emit, signal, cursor, path, scope) => {
    connections.push({ emit, signal, cursor, path, scope })
    await new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve(), { once: true }))
  })
  const event = (id: number): WorkspaceEvent => ({ id: String(id), event: 'job.finished', data: {} })
  return { subscribe, connections, event }
}

describe('workspace SSE connection sharing', () => {
  it('uses one live connection for multiple consumers and replays without duplicate delivery', async () => {
    const { subscribe, connections, event } = setup()
    const a = new AbortController(), b = new AbortController(), one = vi.fn(), two = vi.fn()
    const first = subscribe(one, a.signal, '10', '/events?workspace_epoch=a')
    connections[0].emit(event(12))
    const second = subscribe(two, b.signal, '5', '/events?workspace_epoch=a')
    expect(connections.filter((c) => !c.signal.aborted)).toHaveLength(1)
    expect(connections[1].cursor).toBe('5')
    connections[0].emit(event(20)) // Late frame from the replaced connection.
    connections[1].emit(event(8))
    connections[1].emit(event(12))
    connections[1].emit(event(14))
    expect(one.mock.calls.map(([e]) => e.id)).toEqual(['12', '14'])
    expect(two.mock.calls.map(([e]) => e.id)).toEqual(['8', '12', '14'])
    a.abort(); await first
    expect(connections[1].signal.aborted).toBe(false)
    b.abort(); await second
    expect(connections[1].signal.aborted).toBe(true)
  })

  it('isolates workspaces and scopes, even when their event ids overlap', () => {
    const { subscribe, connections, event } = setup()
    const controllers = Array.from({ length: 3 }, () => new AbortController())
    const callbacks = [vi.fn(), vi.fn(), vi.fn()]
    void subscribe(callbacks[0], controllers[0].signal, '0', '/events?workspace_epoch=a')
    void subscribe(callbacks[1], controllers[1].signal, '0', '/events?workspace_epoch=b')
    void subscribe(callbacks[2], controllers[2].signal, '0', '/events?workspace_epoch=a', 'home')
    connections[1].emit(event(1))
    expect(callbacks[1]).toHaveBeenCalledOnce()
    expect(callbacks[0]).not.toHaveBeenCalled()
    expect(callbacks[2]).not.toHaveBeenCalled()
    controllers.forEach((c) => c.abort())
  })

  it('delivers workspace resnapshot signals without numeric ids to every subscriber', () => {
    const { subscribe, connections, event } = setup()
    const a = new AbortController(), b = new AbortController(), one = vi.fn(), two = vi.fn()
    void subscribe(one, a.signal, '100')
    void subscribe(two, b.signal, '110')
    connections[1].emit({ id: '0', event: 'workspace.changed', data: { resnapshot: true } })
    connections[1].emit(event(1))
    expect(one).toHaveBeenCalledTimes(2)
    expect(two).toHaveBeenCalledTimes(2)
    a.abort(); b.abort()
  })
})
