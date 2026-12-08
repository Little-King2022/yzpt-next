import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  mode: {} as { mode: string; modelopsOpen: boolean; libraryOpen: boolean },
  openDocument: vi.fn(),
  openEntityPage: vi.fn(),
}))
vi.mock('../../src/stores/workbench', () => ({
  useWorkbench: () => ({ openDocument: mocks.openDocument, perform: (action: () => unknown) => action() }),
}))
vi.mock('../../src/stores/mode', () => ({ useWorkbenchMode: () => mocks.mode }))
vi.mock('../../src/stores/settings', () => ({ useSettingsDialog: vi.fn() }))
vi.mock('../../src/app/classicNavigation', () => ({ openEntityPage: mocks.openEntityPage }))

import { useAgentic, type DockDocument } from '../../src/agentic/workspace'

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  mocks.mode = reactive({ mode: 'agentic', modelopsOpen: true, libraryOpen: false })
})

describe('Agentic navigation across the model workshop', () => {
  it.each<DockDocument>(['map', 'overview', 'tasks', 'phenotyping'])(
    'reveals the %s document instead of leaving it behind the workshop', async (document) => {
      const panel = useAgentic()
      panel.panelOpen = false
      panel.showDocument(document)
      await nextTick()
      expect(mocks.mode.modelopsOpen).toBe(false)
      expect(panel.panelOpen).toBe(true)
      expect(panel.workshopContext).toBe(false)
      expect(panel.tab).toBe('map')
      expect(mocks.openDocument).toHaveBeenCalledWith(document)
    },
  )

  it.each([
    ['experiment', 'overview'], ['observation', 'map'], ['job', 'tasks'], ['analysis', 'phenotyping'],
  ] as const)('keeps %s entity links connected to the shared %s document', async (type, document) => {
    mocks.openEntityPage.mockImplementationOnce(async (_type, _id, show) => {
      await show(document, () => true)
      return true
    })
    const panel = useAgentic()
    panel.openEntity(type, 'record-id', 'workspace-id')
    await nextTick()
    expect(mocks.openEntityPage).toHaveBeenCalledWith(type, 'record-id', expect.any(Function), 'workspace-id')
    expect(mocks.mode.modelopsOpen).toBe(false)
    expect(panel.panelOpen).toBe(true)
    expect(panel.document).toBe(document)
    expect(mocks.openDocument).toHaveBeenCalledWith(document)
  })

  it('keeps artifact links available in the workshop context', () => {
    const panel = useAgentic()
    panel.openEntity('artifact', 'artifact-id')
    expect(panel.preview).toEqual({ kind: 'artifact', id: 'artifact-id' })
    expect(panel.tab).toBe('preview')
    expect(panel.workshopContext).toBe(true)
  })

  it('previews a workshop attachment without replacing the CV conversation', () => {
    const panel = useAgentic()
    panel.openPreview({ kind: 'attachment', id: 'cv-file', scope: 'modelops' })
    expect(mocks.mode.modelopsOpen).toBe(true)
    expect(panel.workshopContext).toBe(true)
    expect(panel.panelOpen).toBe(true)
    expect(panel.preview).toEqual({ kind: 'attachment', id: 'cv-file', scope: 'modelops' })
    expect(panel.tab).toBe('preview')
    panel.togglePanel()
    expect(panel.workshopContext).toBe(false)
    expect(mocks.mode.modelopsOpen).toBe(true)
  })

  it('keeps workshop scope for generic attachment links', () => {
    const panel = useAgentic()
    panel.openPreview({ kind: 'attachment', id: 'cv-file' })
    expect(panel.preview).toEqual({ kind: 'attachment', id: 'cv-file', scope: 'modelops' })
  })

  it.each(['projects', 'bot'] as const)('leaves the workshop for the global %s page', (tab) => {
    const panel = useAgentic()
    panel.show(tab)
    expect(mocks.mode.modelopsOpen).toBe(false)
    expect(panel.workshopContext).toBe(false)
    expect(panel.tab).toBe(tab)
  })

  it('does not resurrect a workshop overlay after leaving and re-entering', async () => {
    const panel = useAgentic()
    panel.openPreview({ kind: 'attachment', id: 'cv-file', scope: 'modelops' })
    mocks.mode.modelopsOpen = false
    await nextTick()
    mocks.mode.modelopsOpen = true
    await nextTick()
    expect(panel.workshopContext).toBe(false)
  })

  it('opens only the last requested document when navigation changes in one frame', async () => {
    const panel = useAgentic()
    panel.showDocument('map')
    panel.showDocument('tasks')
    await nextTick()
    expect(mocks.openDocument).toHaveBeenCalledExactlyOnceWith('tasks')
  })
})
