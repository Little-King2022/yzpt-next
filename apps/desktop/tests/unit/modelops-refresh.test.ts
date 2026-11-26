import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { useModelops, type CvTask, type CvTaskDetail } from '../../src/stores/modelops'

const requests = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../../src/api/client', () => ({
  api: () => ({ GET: requests.get }),
  eventStream: vi.fn(async () => {}),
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

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  requests.get.mockImplementation(async (path: string) => {
    if (path === '/api/v1/cv/tasks') return { data: [current] }
    if (path === '/api/v1/cv/tasks/{task_id}') return { data: detail }
    if (path === '/api/v1/cv/jobs') return { data: [{ id: 'job-1', state: 'succeeded' }] }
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

it('reconciles task counts, detail records and jobs after Agent mutations', async () => {
  const store = useModelops()
  store.tasks = [stale]
  store.selectedTaskId = stale.id
  store.detail = { ...detail, task: stale, snapshots: [], splits: [] }

  await store.refreshState()

  expect(store.tasks[0].counts).toMatchObject({ cv_dataset: 1, cv_snapshot: 1 })
  expect(store.detail?.snapshots).toHaveLength(1)
  expect(store.detail?.splits).toHaveLength(1)
  expect(store.jobs).toMatchObject([{ id: 'job-1', state: 'succeeded' }])
  expect(requests.get.mock.calls.map(([path]) => path)).toEqual([
    '/api/v1/cv/tasks',
    '/api/v1/cv/tasks/{task_id}',
    '/api/v1/cv/jobs',
  ])
})
