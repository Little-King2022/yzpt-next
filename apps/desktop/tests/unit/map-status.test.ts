import { describe, expect, it } from 'vitest'
import { mapStatusVisible, type MapStatusContext } from '../../src/shell/mapStatus'

const map: MapStatusContext = {
  workspaceOpen: true,
  workspaceVisible: true,
  mode: 'classic',
  mapDocumentVisible: true,
  libraryOpen: false,
  modelopsOpen: false,
  panelOpen: true,
  panelTab: 'map',
  panelDocument: 'map',
}

describe('global map status visibility', () => {
  it('shows the active Classic map regardless of retained Agentic panel preferences', () => {
    expect(mapStatusVisible(map)).toBe(true)
    expect(
      mapStatusVisible({
        ...map,
        panelOpen: false,
        panelTab: 'preview',
        panelDocument: 'tasks',
        modelopsOpen: true,
      }),
    ).toBe(true)
  })

  it('hides coordinates when the shared map document is not visible', () => {
    expect(mapStatusVisible({ ...map, mapDocumentVisible: false })).toBe(false)
  })

  it('shows the Agentic map only when the shared map is the visible panel document', () => {
    const agentic = { ...map, mode: 'agentic' } as const
    expect(mapStatusVisible(agentic)).toBe(true)
    for (const hidden of [
      { panelOpen: false },
      { libraryOpen: true },
      { modelopsOpen: true },
      { panelTab: 'preview' },
      { panelTab: 'progress' },
      { panelTab: 'artifacts' },
      { panelTab: 'files' },
      { panelTab: 'subagents' },
      { panelTab: 'bot' },
      { panelDocument: 'tasks' },
      { panelDocument: 'phenotyping' },
      { mapDocumentVisible: false },
    ] satisfies Partial<MapStatusContext>[]) {
      expect(mapStatusVisible({ ...agentic, ...hidden }), JSON.stringify(hidden)).toBe(false)
    }
  })

  it.each(['classic', 'agentic'] as const)(
    'hides stale map values without a visible workspace in %s',
    (mode) => {
      expect(mapStatusVisible({ ...map, mode, workspaceOpen: false })).toBe(false)
      expect(mapStatusVisible({ ...map, mode, workspaceVisible: false })).toBe(false)
    },
  )
})
