import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useWorkbench } from '../../src/stores/workbench'
import { useCommands } from '../../src/app/commands'

beforeEach(() => setActivePinia(createPinia()))

describe('Classic document inspector', () => {
  it('opens task documents with useful width and keeps explicit inspection local to each document', async () => {
    const store = useWorkbench()
    store.connected = true
    const commands = useCommands()
    const inspector = commands.byId['view.inspector']
    store.activeDocument = 'map'
    expect(inspector.checked?.()).toBe(true)

    store.activeDocument = 'phenotyping'
    expect(store.inspectorVisible).toBe(false)
    expect(inspector.checked?.()).toBe(false)
    await commands.execute(inspector.id)
    expect(store.inspectorVisible).toBe(true)
    expect(inspector.checked?.()).toBe(true)

    store.activeDocument = 'tasks'
    expect(store.inspectorVisible).toBe(false)
    store.activeDocument = 'phenotyping'
    expect(store.inspectorVisible).toBe(true)
    await commands.execute(inspector.id)
    store.activeDocument = 'map'
    expect(store.inspectorVisible).toBe(true)
    expect(store.panels.inspector).toBe(true)
  })

  it('preserves a collapsed map inspector and resets task overrides when changing projects', () => {
    const store = useWorkbench()
    store.panels.inspector = false
    store.activeDocument = 'modelops'
    store.togglePanel('inspector')
    expect(store.inspectorVisible).toBe(true)
    expect(store.panels.inspector).toBe(false)
    store.activeDocument = 'map'
    expect(store.inspectorVisible).toBe(false)
    store.workspace = { ...store.workspace, path: 'another-project' }
    store.activeDocument = 'modelops'
    expect(store.inspectorVisible).toBe(false)
  })
})
