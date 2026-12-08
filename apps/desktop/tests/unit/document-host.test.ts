import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useWorkbench } from '../../src/stores/workbench'

beforeEach(() => setActivePinia(createPinia()))

describe('document navigation before the lazy workbench is ready', () => {
  it('replays a map click made after opening a project but before the host registers', () => {
    const store = useWorkbench()
    store.workspace = { path: 'new-project', project: null }
    store.openDocument('map')
    store.activeDocument = 'overview'
    const open = vi.fn((type) => {
      store.activeDocument = type
    })
    store.registerDocumentHost(open)
    expect(open).toHaveBeenCalledExactlyOnceWith('map')
    expect(store.activeDocument).toBe('map')
  })

  it('replays only the latest requested document', () => {
    const store = useWorkbench()
    store.workspace = { path: 'project', project: null }
    store.openDocument('map')
    store.openDocument('tasks')
    const open = vi.fn()
    store.registerDocumentHost(open)
    expect(open).toHaveBeenCalledExactlyOnceWith('tasks')
  })

  it('drops a queued request from another project', () => {
    const store = useWorkbench()
    store.workspace = { path: 'old-project', project: null }
    store.openDocument('phenotyping')
    store.workspace = { path: 'new-project', project: null }
    const open = vi.fn()
    store.registerDocumentHost(open)
    expect(open).not.toHaveBeenCalled()
  })

  it('queues after unmount and does not let an older host unregister its replacement', () => {
    const store = useWorkbench()
    store.workspace = { path: 'project', project: null }
    const oldHost = vi.fn(),
      currentHost = vi.fn(),
      nextHost = vi.fn()
    const releaseOld = store.registerDocumentHost(oldHost)
    const releaseCurrent = store.registerDocumentHost(currentHost)
    releaseOld()
    store.openDocument('tasks')
    expect(currentHost).toHaveBeenCalledExactlyOnceWith('tasks')
    expect(oldHost).not.toHaveBeenCalled()
    releaseCurrent()
    store.openDocument('map')
    expect(currentHost).toHaveBeenCalledTimes(1)
    store.registerDocumentHost(nextHost)
    expect(nextHost).toHaveBeenCalledExactlyOnceWith('map')
  })
})
