import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  mode: { mode: 'agentic', modelopsOpen: false, libraryOpen: true },
  workbench: { perform: (action: () => Promise<unknown>) => action(), openDocument: vi.fn() },
}))
vi.mock('../../src/stores/workbench', () => ({ useWorkbench: () => mocks.workbench }))
vi.mock('../../src/stores/mode', () => ({ useWorkbenchMode: () => mocks.mode }))
vi.mock('../../src/stores/settings', () => ({ useSettingsDialog: vi.fn() }))
vi.mock('../../src/app/classicNavigation', () => ({ openEntityPage: vi.fn() }))
vi.mock('../../src/api/client', () => ({ api: () => ({ GET: mocks.get }), unwrap: (value: unknown) => value }))

import { useAgentic } from '../../src/agentic/workspace'
import { useModelops, type CvJob } from '../../src/stores/modelops'
import { preferredStudyImage, studyTimeLabel, type ImageStudy } from '../../src/modelops/imageStudyPresentation'
import { completedImageStudyIds } from '../../src/modelops/turnMonitor'

const study: ImageStudy = {
  id: 'daily-study', name: 'Research', kind: 'analysis', created_at: '',
  image_count: 1248, subject_count: 24,
  files: ['results/leaf_count.png', 'results/projected_leaf_area.png', 'results/statistics.json'],
  summary: { trait: 'projected_leaf_area', time_bin: 'day', time_count: 26 },
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  Object.assign(mocks.mode, { mode: 'agentic', modelopsOpen: false, libraryOpen: true })
  mocks.get.mockResolvedValue(study)
})

describe('saved image-study result navigation', () => {
  it('opens the exact chart even when the workshop was hidden', async () => {
    const store = useModelops()
    store.layout = 'agent'
    await useAgentic().openImageStudy(study.id, study.files![1])
    expect(store.selectedStudyId).toBe(study.id)
    expect(store.selectedStudyFile).toBe(study.files![1])
    expect(store.layout).toBe('workspace')
    expect(store.section).toBe('image-studies')
    expect(mocks.mode.modelopsOpen).toBe(true)
    expect(mocks.mode.libraryOpen).toBe(false)
  })

  it('reveals a requested study when a CV attachment preview is open', async () => {
    mocks.mode.modelopsOpen = true
    const panel = useAgentic()
    panel.openPreview({ kind: 'attachment', id: 'attachment', scope: 'modelops' })
    expect(panel.workshopContext).toBe(true)
    await panel.openImageStudy(study.id)
    expect(panel.workshopContext).toBe(false)
    expect(useModelops().selectedStudyId).toBe(study.id)
  })

  it('preserves the current result when the requested file or study is unavailable', async () => {
    const store = useModelops()
    store.selectedStudyId = 'existing'
    store.section = 'models'
    await expect(useAgentic().openImageStudy(study.id, 'foreign.png')).rejects.toThrow()
    expect(store.selectedStudyId).toBe('existing')
    expect(store.section).toBe('models')
    expect(mocks.mode.modelopsOpen).toBe(false)
    mocks.get.mockRejectedValueOnce(new Error('Missing study'))
    await expect(useAgentic().openImageStudy('missing')).rejects.toThrow('Missing study')
    expect(store.selectedStudyId).toBe('existing')
  })

  it('ignores an older navigation response arriving after a newer selection', async () => {
    let resolveOld!: (value: ImageStudy) => void
    mocks.get.mockImplementationOnce(() => new Promise<ImageStudy>((resolve) => { resolveOld = resolve }))
    const panel = useAgentic()
    const old = panel.openImageStudy('older')
    await vi.waitFor(() => expect(mocks.get).toHaveBeenCalledOnce())
    await panel.openImageStudy(study.id)
    resolveOld({ ...study, id: 'older' })
    await old
    expect(useModelops().selectedStudyId).toBe(study.id)
  })

  it('opens the shared Classic document without changing workbench mode', async () => {
    mocks.mode.mode = 'classic'
    await useAgentic().openImageStudy(study.id)
    expect(mocks.workbench.openDocument).toHaveBeenCalledWith('modelops')
    expect(mocks.mode.mode).toBe('classic')
    expect(mocks.mode.modelopsOpen).toBe(false)
  })

  it('uses the analyzed trait instead of the first filename and distinguishes time scales', () => {
    expect(preferredStudyImage(study)).toBe('results/projected_leaf_area.png')
    expect(studyTimeLabel(study)).toBe('按天 · 26 天')
    expect(studyTimeLabel({ ...study, summary: { time_bin: 'observation', time_count: 52 } })).toBe('原始时间点 · 52 时点')
  })

  it('shows published studies once and excludes failed or unpublished computations', () => {
    const job = { state: 'succeeded', publication_state: 'published', result: { op: 'image_study', study: { id: study.id } } }
    expect(completedImageStudyIds([
      job, job,
      { ...job, state: 'failed', result: { op: 'image_study', study: { id: 'failed' } } },
      { ...job, publication_state: 'pending', result: { op: 'image_study', study: { id: 'pending' } } },
    ] as unknown as CvJob[])).toEqual([study.id])
  })
})
