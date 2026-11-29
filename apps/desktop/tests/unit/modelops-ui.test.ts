import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { headlineMetricKey, taskStatusBadge } from '../../src/modelops/metrics'
import { useModelops, type CvTask } from '../../src/stores/modelops'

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
})
