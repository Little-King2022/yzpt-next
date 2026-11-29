import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const authFetchMock = vi.hoisted(() => vi.fn())
vi.mock('../../src/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api/client')>()
  return { ...actual, authorizedFetch: authFetchMock }
})

import {
  acquireAuthorizedImage,
  clearAuthorizedImageCache,
  peekAuthorizedImage,
  preloadAuthorizedImage,
  releaseAuthorizedImage,
} from '../../src/agentic/imageCache'
import { argumentHint, toolIcon, toolLabel } from '../../src/agentic/toolNames'
import { headlineMetricKey, taskStatusBadge } from '../../src/modelops/metrics'
import {
  extractTurnJobIds,
  formatCompactDuration,
  isSoloAwaitJobsSegment,
  resolveLinkedChartPoint,
  summarizeEvaluationEffect,
  summarizeTrainingEffect,
} from '../../src/modelops/turnMonitor'
import type { AgentRun } from '../../src/stores/agent'
import { useModelops, type CvJob, type CvTask } from '../../src/stores/modelops'

function makeTask(stageStates: Record<string, 'pending' | 'active' | 'done' | 'attention'>, datasets = 0): CvTask {
  const names = [
    'search',
    'applicability',
    'annotation_spec',
    'annotation',
    'training',
    'evaluation',
    'registration',
    'monitoring',
  ] as const
  return {
    id: 'task-1',
    name: '测试任务',
    task_type: 'semantic_segmentation',
    classes: ['稻穗'],
    description: '',
    applicability: {},
    status: 'active',
    origin: {},
    references: [],
    conversation_ids: [],
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
    stages: names.map((stage) => ({ stage, state: stageStates[stage] ?? 'pending', count: 0 })),
    counts: { cv_dataset: datasets },
  } as CvTask
}

describe('modelops UI metrics and routing', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('picks the right headline metric label for each task type', () => {
    expect(headlineMetricKey('object_detection')).toBe('map50')
    expect(headlineMetricKey('instance_segmentation')).toBe('maskMap50')
    expect(headlineMetricKey('semantic_segmentation')).toBe('miou')
    expect(headlineMetricKey('image_classification')).toBe('top1')
  })

  it('derives concise status badges without misleading stage denominators', () => {
    expect(taskStatusBadge(makeTask({}, 0)).label).toBe('statusNeedData')
    expect(taskStatusBadge(makeTask({}, 1)).label).toBe('statusPreparing')
    expect(taskStatusBadge(makeTask({ training: 'active' }, 1)).label).toBe('statusTraining')
    expect(taskStatusBadge(makeTask({ training: 'done' }, 1)).label).toBe('statusReadyEval')
    expect(taskStatusBadge(makeTask({ evaluation: 'done' }, 1)).label).toBe('statusReadyRegister')
    expect(taskStatusBadge(makeTask({ registration: 'done' }, 1)).label).toBe('registered')
    expect(taskStatusBadge(makeTask({ annotation: 'attention' }, 1)).label).toBe('attention')
  })

  it('routes legacy readiness targets and coordinates agent/workspace layout', () => {
    const store = useModelops()
    store.openView('discovery')
    expect(store.section).toBe('tasks')
    expect(store.view).toBe('overview')
    expect(store.overviewSub).toBe('summary')

    store.openView('applicability')
    expect(store.view).toBe('overview')
    expect(store.overviewSub).toBe('applicability')

    store.openView('features')
    expect(store.view).toBe('training')
    expect(store.trainingSub).toBe('features')

    store.openView('register_candidate')
    expect(store.view).toBe('evaluation')

    store.layout = 'agent'
    store.openView('models')
    expect(store.section).toBe('models')
    expect(store.layout).toBe('split')

    store.layout = 'workspace'
    store.askAgent('推进下一步', true)
    expect(store.layout).toBe('split')
    expect(store.pendingAgentPrompt?.text).toBe('推进下一步')
    expect(store.pendingAgentPrompt?.send).toBe(true)
  })

  it('localizes CV Model Ops tool names and extracts concise argument hints', () => {
    expect(toolLabel('submit_cv_training')).toBe('提交模型训练')
    expect(toolLabel('evaluate_cv_candidate')).toBe('提交独立测试评估')
    expect(toolIcon('submit_cv_training')).toBe('data_usage')
    expect(toolIcon('await_jobs')).toBe('history')
    expect(argumentHint('{"request":{"family":"segformer","epochs":50}}')).toBe('segformer · 50e')
    expect(argumentHint('{"repo_id":"nvidia/mit-b0"}')).toBe('nvidia/mit-b0')
  })

  it('tracks turn CV jobs across live watch and post-completion continuation', () => {
    const run = {
      id: 'run-train',
      conversation_id: 'conv-1',
      watched_jobs: [],
    } as unknown as AgentRun
    const jobs = [
      { id: 'job-train', owner_run_id: 'run-train', state: 'succeeded', params: { op: 'train' } },
      { id: 'job-other', owner_run_id: 'run-other', state: 'running', params: { op: 'train' } },
    ] as unknown as CvJob[]
    const ids = extractTurnJobIds(
      run,
      [
        {
          kind: 'tool',
          id: 'call-1',
          name: 'submit_cv_training',
          args: '{}',
          result: '{"id":"job-train"}',
          status: 'done',
        },
        {
          kind: 'tool',
          id: 'call-2',
          name: 'await_jobs',
          args: '{"job_ids":["job-train"]}',
          status: 'done',
        },
      ],
      jobs,
    )
    expect(ids).toEqual(['job-train'])
    expect(
      isSoloAwaitJobsSegment([
        { kind: 'tool', id: 'call-2', name: 'await_jobs', args: '{}', status: 'done' },
      ]),
    ).toBe(true)
    expect(
      isSoloAwaitJobsSegment([
        { kind: 'tool', id: 'call-2', name: 'await_jobs', args: '{}', status: 'error' },
      ]),
    ).toBe(false)
  })

  it('derives live training KPIs, best-epoch gain, ETA and accuracy+loss chart pairing', () => {
    const summary = summarizeTrainingEffect(
      [
        {
          epoch: 1,
          epochs: 50,
          elapsed_seconds: 120,
          final: false,
          metrics: {
            'train/loss': 0.4489,
            'val/loss': 0.1988,
            'metrics/mIoU': 0.8571,
            'metrics/IoU(FG)': 0.7544,
            'metrics/dice': 0.86,
            'metrics/pixel_accuracy': 0.9641,
            'metrics/IoU(穗)': 0.7544,
          },
        },
        {
          epoch: 10,
          epochs: 50,
          elapsed_seconds: 900,
          final: false,
          metrics: {
            'train/loss': 0.138,
            'val/loss': 0.139,
            'metrics/mIoU': 0.8908,
            'metrics/IoU(FG)': 0.8104,
            'metrics/dice': 0.8953,
            'metrics/pixel_accuracy': 0.9743,
            'metrics/IoU(穗)': 0.8104,
          },
        },
      ],
      'semantic_segmentation',
    )
    expect(summary.currentEpoch).toBe(10)
    expect(summary.totalEpochs).toBe(50)
    expect(summary.bestEpoch).toBe(10)
    expect(summary.etaSeconds).toBe(3600)
    expect(formatCompactDuration(summary.etaSeconds)).toBe('1h')
    expect(summary.kpis[0]).toMatchObject({
      label: '验证集 mIoU',
      value: '0.891',
      delta: '+0.034',
      deltaPositive: true,
      primary: true,
    })
    expect(summary.kpis.map((item) => item.key)).toEqual(['headline', 'dice', 'class_iou', 'loss'])
    expect(summary.series.slice(0, 2).map((item) => item.key)).toEqual([
      'metrics/mIoU',
      'val/loss',
    ])
  })

  it('summarizes independent evaluation metrics and ONNX parity', () => {
    const evalSummary = summarizeEvaluationEffect(
      {
        data: {
          test_images: 474,
          test_groups: 2,
          metrics: { miou: 0.8717, foreground_iou: 0.7808, dice: 0.8769 },
          onnx_metrics: { miou: 0.8717 },
          coverage: { mae: 1.525, r2: 0.942 },
          parity: { passed: true },
        },
      },
      'semantic_segmentation',
    )
    expect(evalSummary.testImages).toBe(474)
    expect(evalSummary.testGroups).toBe(2)
    expect(evalSummary.parityPassed).toBe(true)
    expect(evalSummary.kpis[0]).toMatchObject({
      label: '测试集 mIoU',
      value: '0.872',
      sub: 'ONNX 0.872',
    })
    expect(evalSummary.kpis.some((item) => item.key === 'coverage_mae')).toBe(true)
  })

  it('synchronizes linked chart crosshairs by epoch and isolates when unlinked', () => {
    const lossPoints = [
      { x: 1, y: 0.448 },
      { x: 5, y: 0.212 },
      { x: 10, y: 0.139 },
    ]
    expect(resolveLinkedChartPoint(lossPoints, null, true, 5)).toEqual({ x: 5, y: 0.212 })
    expect(resolveLinkedChartPoint(lossPoints, null, false, 5)).toBeNull()
    expect(resolveLinkedChartPoint(lossPoints, 2, true, 1)).toEqual({ x: 10, y: 0.139 })

    const store = useModelops()
    expect(store.chartLinked).toBe(true)
    store.chartLinked = false
    expect(store.chartLinked).toBe(false)
  })

  it('deduplicates concurrent image preloads and serves cached object URLs synchronously', async () => {
    clearAuthorizedImageCache()
    authFetchMock.mockReset()
    let resolveFetch!: (response: Response) => void
    authFetchMock.mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve
        }),
    )
    const createUrlSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview-1')
    const revokeUrlSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)

    try {
      preloadAuthorizedImage('/api/v1/cv/training/r1/previews/img1.jpg?mode=truth&full=true', 'modelops')
      const pendingAcquire = acquireAuthorizedImage(
        '/api/v1/cv/training/r1/previews/img1.jpg?mode=truth&full=true',
        'modelops',
      )
      expect(authFetchMock).toHaveBeenCalledTimes(1)

      resolveFetch(new Response(new Blob(['jpeg-bytes'], { type: 'image/jpeg' }), { status: 200 }))
      const url = await pendingAcquire
      expect(url).toBe('blob:preview-1')

      // Subsequent layer toggles hit the synchronous cache with zero extra network calls.
      const instant = peekAuthorizedImage(
        '/api/v1/cv/training/r1/previews/img1.jpg?mode=truth&full=true',
        'modelops',
      )
      expect(instant).toBe('blob:preview-1')
      expect(authFetchMock).toHaveBeenCalledTimes(1)

      releaseAuthorizedImage('/api/v1/cv/training/r1/previews/img1.jpg?mode=truth&full=true', 'modelops')
      releaseAuthorizedImage('/api/v1/cv/training/r1/previews/img1.jpg?mode=truth&full=true', 'modelops')
      expect(revokeUrlSpy).not.toHaveBeenCalled()
    } finally {
      clearAuthorizedImageCache()
      createUrlSpy.mockRestore()
      revokeUrlSpy.mockRestore()
    }
  })
})
