import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  store: {
    workspace: { path: 'workspace', project: { id: 'project' } },
    experiments: [{ id: 'corn' }, { id: 'wheat' }],
    observations: [{ id: 'june', parent_id: 'corn' }],
    datasetId: '',
    refreshHierarchy: vi.fn(),
    switchObservation: vi.fn(),
    selectExperiment: vi.fn(),
    openDocument: vi.fn(),
  },
  change: vi.fn(),
  get: vi.fn(),
}))
vi.mock('../../src/stores/workbench', () => ({ useWorkbench: () => mocks.store }))
vi.mock('../../src/stores/mode', () => ({ useWorkbenchMode: () => ({ change: mocks.change }) }))
vi.mock('../../src/api/client', () => ({
  api: () => ({ GET: mocks.get }),
  unwrap: (value: unknown) => value,
}))
import { openClassicPage } from '../../src/app/classicNavigation'

beforeEach(() => {
  vi.clearAllMocks()
  mocks.store.switchObservation.mockResolvedValue(true)
  mocks.store.selectExperiment.mockResolvedValue(true)
  mocks.get.mockResolvedValue([{ id: 'rgb', parent_id: 'june', data: { kind: 'raster' } }])
  mocks.store.datasetId = ''
})

describe('Classic navigation', () => {
  it('refreshes the hierarchy, selects the target and switches only after selection succeeds', async () => {
    expect(await openClassicPage({ page: 'map', datasetId: 'rgb', workspaceId: 'project' })).toBe(
      true,
    )
    expect(mocks.store.refreshHierarchy).toHaveBeenCalledOnce()
    expect(mocks.store.switchObservation).toHaveBeenCalledWith('june', expect.any(Function))
    expect(mocks.store.datasetId).toBe('rgb')
    expect(mocks.change).toHaveBeenCalledWith('classic')
    expect(mocks.store.openDocument).toHaveBeenLastCalledWith('map')
  })

  it('preserves the mode and document when leaving an edited observation is cancelled', async () => {
    mocks.store.switchObservation.mockResolvedValue(false)
    expect(await openClassicPage({ page: 'map', observationId: 'june' })).toBe(false)
    expect(mocks.change).not.toHaveBeenCalled()
    expect(mocks.store.openDocument).not.toHaveBeenCalled()
    mocks.store.selectExperiment.mockResolvedValue(false)
    expect(await openClassicPage({ page: 'overview', experimentId: 'corn' })).toBe(false)
    expect(mocks.change).not.toHaveBeenCalled()
  })

  it.each([
    { page: 'unknown' },
    { page: 'overview', workspaceId: 'other-project' },
    { page: 'overview', experimentId: 'deleted' },
    { page: 'map', observationId: 'deleted' },
    { page: 'map', experimentId: 'wheat', observationId: 'june' },
    { page: 'map', observationId: 'other', datasetId: 'rgb' },
    { page: 'table', datasetId: 'rgb' },
  ])('rejects unavailable or inconsistent targets: %j', async (target) => {
    await expect(openClassicPage(target)).rejects.toThrow()
    expect(mocks.store.switchObservation).not.toHaveBeenCalled()
    expect(mocks.store.selectExperiment).not.toHaveBeenCalled()
    expect(mocks.change).not.toHaveBeenCalled()
  })
})
