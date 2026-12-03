export interface WorkspaceEvent { id: string; event: string; data: unknown }
type Scope = 'home' | 'modelops'
type Listener = { callback: (event: WorkspaceEvent) => void; cursor: bigint }
type ReadStream = (callback: Listener['callback'], signal: AbortSignal, cursor: string, path: string, scope?: Scope) => Promise<void>

/** Share one physical SSE connection per scope/epoch while retaining each consumer's cursor. */
export function createSharedEventStreams(read: ReadStream) {
  const streams = new Map<string, { listeners: Set<Listener>; controller?: AbortController }>()
  const cursor = (value: string) => /^\d+$/.test(value) ? BigInt(value) : 0n
  return (callback: Listener['callback'], signal: AbortSignal, initial = '0', path = '/api/v1/events', scope?: Scope): Promise<void> => {
    if (signal.aborted) return Promise.resolve()
    const key = `${scope ?? 'project'}:${path}`
    const stream = streams.get(key) ?? { listeners: new Set<Listener>() }
    streams.set(key, stream)
    const listener: Listener = { callback, cursor: cursor(initial) }
    stream.listeners.add(listener)
    const stopped = new Promise<void>((resolve) => {
      signal.addEventListener('abort', () => {
        stream.listeners.delete(listener)
        if (!stream.listeners.size) {
          stream.controller?.abort()
          if (streams.get(key) === stream) streams.delete(key)
        }
        resolve()
      }, { once: true })
    })
    // A late subscriber may need older events. Replay from the earliest consumer cursor;
    // consumers already ahead ignore duplicates. Aborted transports cannot deliver late frames.
    stream.controller?.abort()
    const controller = new AbortController()
    stream.controller = controller
    const from = [...stream.listeners].reduce((min, item) => item.cursor < min ? item.cursor : min, listener.cursor)
    void read((event) => {
      if (controller.signal.aborted) return
      const reset = event.event === 'workspace.changed' && !!(event.data as { resnapshot?: boolean } | null)?.resnapshot
      const id = cursor(event.id)
      for (const consumer of [...stream.listeners]) {
        if (!reset && id <= consumer.cursor) continue
        consumer.cursor = reset ? 0n : id
        try { consumer.callback(event) } catch (error) { console.error('Workspace event handler failed', error) }
      }
    }, controller.signal, from.toString(), path, scope).catch((error) => {
      if (!controller.signal.aborted) console.error('Workspace event stream failed', error)
    })
    return stopped
  }
}
