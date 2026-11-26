import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { useModelops, type CvTask, type CvTaskDetail } from '../../src/stores/modelops'

const requests = vi.hoisted(() => ({ get: vi.fn(), stream: vi.fn(async () => {}) }))
vi.mock('../../src/api/client', () => ({
  api: () => ({ GET: requests.get }),
  eventStream: requests.stream,
  unwrap: (value: { data: unknown }) => value.data,
}))

const stages = [
  { stage: 'annotation', state: 'done', count: 1 },
  { stage: 'training', state: 'pending', count: 0 },
]
const stale = {
  id: 'task-1',
  name: '麦穗检测',
  task_type: 'object_detection',
  classes: ['麦穗'],
  status: 'active',
  stages,
  counts: { cv_dataset: 1, cv_snapshot: 0 },
  conversation_ids: ['session-1'],
} as unknown as CvTask
const current = { ...stale, counts: { cv_dataset: 1, cv_snapshot: 1 } } as CvTask
const detail = {
  task: current,
  datasets: [{ id: 'dataset-1' }],
  snapshots: [{ id: 'snapshot-1' }],
  splits: [{ id: 'split-1' }],
} as unknown as CvTaskDetail
const registered = { id: 'rice-segformer-v1', task: 'semantic_segmentation' }
const chosen = { defaults: { 'task:semantic_segmentation': registered.id }, history: [] }
let released: boolean

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  released = true
  requests.get.mockImplementation(async (path: string) => {
    if (path === '/api/v1/cv/tasks') return { data: [current] }
    if (path === '/api/v1/cv/tasks/{task_id}') return { data: detail }
    if (path === '/api/v1/cv/jobs') return { data: [{ id: 'job-1', state: 'succeeded' }] }
    if (path === '/api/v1/cv/models') return { data: released ? [registered] : [] }
    if (path === '/api/v1/cv/models/defaults')
      return { data: released ? chosen : { defaults: {}, history: [] } }
    if (path === '/api/v1/cv/runtime' || path === '/api/v1/cv/hub/settings')
      return { data: {} }
    if (path === '/api/v1/cv/examples') return { data: [] }
    if (path === '/api/v1/cv/training/{training_run_id}/metrics') return { data: [] }
    if (path === '/api/v1/cv/datasets/{dataset_id}/samples')
      return {
        data: {
          dataset_id: 'dataset-1',
          task_type: 'object_detection',
          classes: ['麦穗'],
          total: 1,
          offset: 0,
          limit: 8,
          samples: [
            {
              id: 'i000001',
              file: 'images/a.png',
              width: 640,
              height: 480,
              group: 'a',
              object_count: 2,
              class_counts: { 麦穗: 2 },
              preview_url: '/preview.jpg',
            },
          ],
        },
      }
    throw new Error(`Unexpected request: ${path}`)
  })
})

it('loads bounded annotated dataset samples into the shared workshop store', async () => {
  const store = useModelops()
  const page = await store.loadDatasetSamples('dataset-1')
  expect(page.samples[0]).toMatchObject({ object_count: 2, class_counts: { 麦穗: 2 } })
  expect(store.datasetSamples['dataset-1']).toStrictEqual(page)
})

it('reconciles task counts, detail, jobs, library and defaults after Agent mutations', async () => {
  const store = useModelops()
  store.tasks = [stale]
  store.selectedTaskId = stale.id
  store.detail = { ...detail, task: stale, snapshots: [], splits: [] }

  await store.refreshState()

  expect(store.tasks[0].counts).toMatchObject({ cv_dataset: 1, cv_snapshot: 1 })
  expect(store.detail?.snapshots).toHaveLength(1)
  expect(store.detail?.splits).toHaveLength(1)
  expect(store.jobs).toMatchObject([{ id: 'job-1', state: 'succeeded' }])
  expect(store.models).toEqual([registered])
  expect(store.defaults).toEqual(chosen)
  expect(requests.get.mock.calls.map(([path]) => path)).toEqual([
    '/api/v1/cv/tasks',
    '/api/v1/cv/tasks/{task_id}',
    '/api/v1/cv/jobs',
    '/api/v1/cv/models',
    '/api/v1/cv/models/defaults',
  ])
})

it.each(['domain.changed', 'job.finished'])('refreshes the open workshop on %s', async (event) => {
  vi.useFakeTimers()
  const store = useModelops()
  try {
    released = false
    await store.attach()
    expect(store.models).toEqual([])
    const [onEvent] = requests.stream.mock.calls[0] as unknown as [
      (message: { event: string; data: unknown }) => void,
    ]
    released = true
    onEvent({ event, data: { kind: 'model_release', id: 'record-1' } })
    await vi.advanceTimersByTimeAsync(300)
    expect(store.models).toEqual([registered])
    expect(store.defaults).toEqual(chosen)
  } finally {
    store.detach()
    vi.useRealTimers()
  }
})

it('keeps epoch writes on the metrics path and refreshes full detail at Job completion', async () => {
  vi.useFakeTimers()
  const store = useModelops()
  try {
    await store.attach()
    const [onEvent] = requests.stream.mock.calls[0] as unknown as [
      (message: { event: string; data: unknown }) => void,
    ]
    const job = { id: 'train-job', params: { op: 'train', training_run_id: 'training-1' } }
    const run = { kind: 'cv_training_run', id: 'training-1' }
    onEvent({ event: 'job.created', data: { ...job, state: 'queued' } })
    await vi.advanceTimersByTimeAsync(300)
    requests.get.mockClear()

    for (let epoch = 1; epoch <= 20; epoch++) {
      onEvent({ event: 'job.updated', data: { ...job, state: 'running', progress: epoch / 20 } })
      onEvent({ event: 'domain.changed', data: run })
      await vi.advanceTimersByTimeAsync(1000)
    }
    expect(requests.get.mock.calls.map(([path]) => path)).toEqual(
      Array(20).fill('/api/v1/cv/training/{training_run_id}/metrics'),
    )
    expect(store.jobFor(job.id)?.progress).toBe(1)
    requests.get.mockClear()

    onEvent({ event: 'domain.changed', data: run })
    onEvent({ event: 'job.finished', data: { ...job, state: 'succeeded' } })
    await vi.advanceTimersByTimeAsync(300)
    expect(requests.get.mock.calls.map(([path]) => path)).toEqual([
      '/api/v1/cv/tasks',
      '/api/v1/cv/tasks/{task_id}',
      '/api/v1/cv/jobs',
      '/api/v1/cv/models',
      '/api/v1/cv/models/defaults',
    ])
  } finally {
    store.detach()
    vi.useRealTimers()
  }
})
