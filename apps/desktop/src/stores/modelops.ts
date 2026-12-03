import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import type { components } from '../api/schema'
import { api, eventStream, unwrap } from '../api/client'

export type CvTask = components['schemas']['CvTaskView']
export type CvTaskDetail = components['schemas']['TaskDetail']
export type CvRuntime = components['schemas']['CvRuntimeStatus']
export type CvModel = components['schemas']['ModelAddin']
export type CvRecord = components['schemas']['RecordSummary']
export type CvTrainingRun = components['schemas']['TrainingRunSummary']
export type CvJob = components['schemas']['JobView']
export type CvHubSettings = components['schemas']['HubSettings']
export type TrainingMetric = components['schemas']['TrainingMetric']
export type WorkshopSection = 'tasks' | 'models' | 'image-studies'
export type WorkshopView = 'overview' | 'datasets' | 'annotations' | 'training' | 'evaluation'
export type OverviewSubView = 'summary' | 'search' | 'applicability'
export type TrainingSubView = 'runs' | 'features'
export type WorkshopLayout = 'split' | 'workspace' | 'agent'
export type CvExample = components['schemas']['ExampleView']
export type HubModel = components['schemas']['HubModelSummary']
export type HubDataset = components['schemas']['HubDatasetSummary']
export type CandidateReference = components['schemas']['CandidateReference']

const LAYOUT_KEY = 'yzpt.modelops.layout.v3'
const LEGACY_DOCK_KEY = 'yzpt.modelops.workspace-dock.v2'
const CHART_LINK_KEY = 'yzpt.modelops.chart-link.v1'

function loadChartLinked(): boolean {
  try {
    const raw = localStorage.getItem(CHART_LINK_KEY)
    if (raw === '0' || raw === 'false') return false
    if (raw === '1' || raw === 'true') return true
  } catch {
    // Preference only.
  }
  return true
}

function loadLayout(): WorkshopLayout {
  try {
    const raw = localStorage.getItem(LAYOUT_KEY)
    if (raw === 'split' || raw === 'workspace' || raw === 'agent') return raw
    const legacy = JSON.parse(localStorage.getItem(LEGACY_DOCK_KEY) || '{}') as { open?: boolean }
    if (legacy.open === false) return 'agent'
  } catch {
    // Layout preference only.
  }
  return 'split'
}

/** Model workshop data shared by the Agentic page and the Classic document (D-70). */
export const useModelops = defineStore('modelops', () => {
  /** Active and archived tasks, newest first. */
  const allTasks = ref<CvTask[]>([])
  const tasks = computed(() => allTasks.value.filter((task) => task.status !== 'archived'))
  const archivedTasks = computed(() =>
    allTasks.value.filter((task) => task.status === 'archived'),
  )
  const selectedTaskId = ref('')
  const selectedStudyId = ref('')
  const selectedStudyFile = ref('')
  const studyNavigation = ref(0)
  const detail = ref<CvTaskDetail | null>(null)
  const runtime = ref<CvRuntime | null>(null)
  const models = ref<CvModel[]>([])
  const defaults = ref<components['schemas']['ModelDefaults']>({ defaults: {}, history: [] })
  const hub = ref<CvHubSettings | null>(null)
  const jobs = ref<CvJob[]>([])
  const metrics = ref<Record<string, TrainingMetric[]>>({})
  const datasetSamples = ref<Record<string, components['schemas']['DatasetSamplePage']>>({})
  const examples = ref<CvExample[]>([])
  const section = ref<WorkshopSection>('tasks')
  const view = ref<WorkshopView>('overview')
  const overviewSub = ref<OverviewSubView>('summary')
  const trainingSub = ref<TrainingSubView>('runs')
  const layout = ref<WorkshopLayout>(loadLayout())
  const chartLinked = ref<boolean>(loadChartLinked())
  const pendingAgentPrompt = ref<{ text: string; send: boolean; nonce: number } | null>(null)
  const pendingAnnotationTarget = ref<{ datasetId: string; imageId: string; nonce: number } | null>(
    null,
  )
  const loaded = ref(false)
  let controller: AbortController | undefined
  let modelRefresh = 0
  /** Views changed by Agent tools, MCP, Jobs or another window, refreshed together. */
  const stale = { state: false, models: false, examples: false }
  let refreshTimer: ReturnType<typeof setTimeout> | undefined
  let refreshing = false

  watch(layout, (value) => {
    try {
      localStorage.setItem(LAYOUT_KEY, value)
    } catch {
      // Layout preference only.
    }
  })

  watch(chartLinked, (value) => {
    try {
      localStorage.setItem(CHART_LINK_KEY, value ? '1' : '0')
    } catch {
      // Preference only.
    }
  })

  const selectedTask = computed(() => tasks.value.find((task) => task.id === selectedTaskId.value))
  const activeJobs = computed(() =>
    jobs.value.filter((job) => ['queued', 'running'].includes(job.state)),
  )
  const jobFor = (id: string | null | undefined) => jobs.value.find((job) => job.id === id)

  async function refreshTasks() {
    allTasks.value = unwrap(
      await api().GET('/api/v1/cv/tasks', { params: { query: { include_archived: true } } }),
    )
    if (selectedTaskId.value && !tasks.value.some((task) => task.id === selectedTaskId.value))
      selectedTaskId.value = ''
    if (!selectedTaskId.value && tasks.value[0]) selectedTaskId.value = tasks.value[0].id
  }
  async function refreshDetail() {
    const id = selectedTaskId.value
    if (!id) {
      detail.value = null
      return
    }
    const value = unwrap(
      await api().GET('/api/v1/cv/tasks/{task_id}', { params: { path: { task_id: id } } }),
    )
    if (id === selectedTaskId.value) detail.value = value
    const index = allTasks.value.findIndex((task) => task.id === id)
    if (index >= 0) allTasks.value[index] = value.task
  }
  async function refreshRuntime() {
    runtime.value = unwrap(await api().GET('/api/v1/cv/runtime'))
  }
  async function refreshModels() {
    const refresh = ++modelRefresh
    const [library, chosen] = await Promise.all([
      api().GET('/api/v1/cv/models'),
      api().GET('/api/v1/cv/models/defaults'),
    ])
    const nextModels = unwrap(library)
    const nextDefaults = unwrap(chosen)
    if (refresh !== modelRefresh) return
    models.value = nextModels
    defaults.value = nextDefaults
  }
  async function refreshJobs() {
    jobs.value = unwrap(await api().GET('/api/v1/cv/jobs'))
  }
  /** Reconcile all task-derived views after Agent tools or Jobs mutate workshop records. */
  async function refreshState() {
    await refreshTasks()
    await Promise.all([refreshDetail(), refreshJobs(), refreshModels()])
  }
  async function refreshExamples() {
    examples.value = unwrap(await api().GET('/api/v1/cv/examples'))
  }
  async function installExample(id: string) {
    const job = unwrap(
      await api().POST('/api/v1/cv/examples/{example_id}:install', {
        params: { path: { example_id: id } },
      }),
    )
    jobs.value.unshift(job)
    await refreshExamples()
    return job
  }
  async function deleteTask(id: string) {
    unwrap(await api().DELETE('/api/v1/cv/tasks/{task_id}', { params: { path: { task_id: id } } }))
    allTasks.value = allTasks.value.filter((task) => task.id !== id)
    if (selectedTaskId.value === id) {
      selectedTaskId.value = tasks.value[0]?.id ?? ''
      detail.value = null
      await refreshDetail()
    }
    await refreshExamples()
  }
  async function deleteDataset(id: string) {
    unwrap(
      await api().DELETE('/api/v1/cv/datasets/{dataset_id}', {
        params: { path: { dataset_id: id } },
      }),
    )
    await refreshDetail()
  }
  /** Deletes a user-library version; the backend refuses bundled models and current defaults. */
  async function deleteModel(id: string) {
    const removed = unwrap(
      await api().DELETE('/api/v1/cv/models/{model_id}', { params: { path: { model_id: id } } }),
    )
    models.value = models.value.filter((model) => model.id !== id)
    await Promise.all([refreshModels(), refreshDetail()])
    return removed
  }
  async function refreshHub() {
    hub.value = unwrap(await api().GET('/api/v1/cv/hub/settings'))
  }
  async function searchHubModels(query: string) {
    return unwrap(
      await api().GET('/api/v1/cv/hub/models', {
        params: {
          query: { query: query || null, task: selectedTask.value?.task_type ?? null, limit: 20 },
        },
      }),
    )
  }
  async function searchHubDatasets(query: string) {
    return unwrap(
      await api().GET('/api/v1/cv/hub/datasets', {
        params: {
          query: { query: query || null, task: selectedTask.value?.task_type ?? null, limit: 20 },
        },
      }),
    )
  }
  async function updateReferences(references: components['schemas']['CandidateReference'][]) {
    if (!selectedTaskId.value) return
    await patchTask(selectedTaskId.value, { references })
    await refreshDetail()
  }
  async function load() {
    await Promise.all([
      refreshTasks(),
      refreshRuntime(),
      refreshModels(),
      refreshJobs(),
      refreshHub(),
    ])
    await Promise.all([refreshDetail(), refreshExamples()])
    loaded.value = true
  }
  /**
   * Coalesces change events: the first marks the views stale and starts a short timer; events
   * during the timer or an in-flight refresh only mark views stale, so a busy stream cannot
   * postpone the refresh and a change seen mid-request triggers one more pass.
   */
  function scheduleRefresh(part: keyof typeof stale) {
    stale[part] = true
    if (refreshTimer || refreshing) return
    refreshTimer = setTimeout(() => void flushRefresh(), 200)
  }
  async function flushRefresh() {
    refreshTimer = undefined
    const { state, models: library, examples: catalog } = stale
    Object.assign(stale, { state: false, models: false, examples: false })
    refreshing = true
    try {
      await Promise.all([
        state ? refreshState() : library ? refreshModels() : undefined,
        catalog ? refreshExamples() : undefined,
      ])
    } catch {
      // The next change event or view action reconciles again.
    } finally {
      refreshing = false
    }
    if (controller && Object.values(stale).some(Boolean))
      refreshTimer = setTimeout(() => void flushRefresh(), 200)
  }
  function listen(cursor: string) {
    if (controller) return
    controller = new AbortController()
    void eventStream(
      (event) => {
        if (event.event === 'domain.changed') {
          const record = event.data as { kind?: string; id?: string } | null
          // Library files and defaults live outside the workshop records (register, delete,
          // set default, project-side install), so their change refreshes the library only.
          if (record?.kind === 'model_library') {
            scheduleRefresh('models')
            return
          }
          // An active training Job already streams progress and metrics. Refresh its records
          // on Job creation and completion, including when individual epochs are far apart.
          if (record?.kind === 'cv_training_run' && record.id &&
              activeJobs.value.some((job) => job.params?.training_run_id === record.id))
            return
          if (record?.kind === 'cv_task' || record?.kind === 'cv_example') scheduleRefresh('examples')
          scheduleRefresh('state')
          return
        }
        if (!event.event.startsWith('job.') && event.event !== 'artifact.created') return
        const job = event.data as CvJob
        if (event.event.startsWith('job.') && job?.id) {
          const index = jobs.value.findIndex((item) => item.id === job.id)
          if (index >= 0) jobs.value[index] = job
          else jobs.value.unshift(job)
          const params = (job.params ?? {}) as Record<string, unknown>
          if (
            params.op === 'train' &&
            event.event === 'job.updated' &&
            typeof params.training_run_id === 'string'
          )
            void loadMetrics(params.training_run_id).catch(() => undefined)
          if (params.op === 'runtime_install' && event.event === 'job.finished')
            void refreshRuntime().catch(() => undefined)
        }
        if (event.event === 'job.finished' || event.event === 'job.created') scheduleRefresh('state')
        const finishedParams = (job?.params ?? {}) as Record<string, unknown>
        if (event.event === 'job.finished' && finishedParams.op === 'install_example')
          scheduleRefresh('examples')
      },
      controller.signal,
      cursor,
      '/api/v1/cv/events',
    )
  }
  function stop() {
    controller?.abort()
    controller = undefined
    clearTimeout(refreshTimer)
    refreshTimer = undefined
    Object.assign(stale, { state: false, models: false, examples: false })
  }
  /** Latest persisted workshop event id. Read before loading so no change in between is lost. */
  async function eventCursor() {
    try {
      return String(unwrap(await api().GET('/api/v1/cv/events/cursor')).cursor)
    } catch {
      return '0'
    }
  }
  /** The Agentic page and the Classic document can both be mounted; events stop with the last. */
  let users = 0
  async function attach() {
    users++
    const cursor = await eventCursor()
    await load()
    if (users) listen(cursor)
  }
  function detach() {
    users = Math.max(0, users - 1)
    if (!users) stop()
  }
  async function select(taskId: string) {
    section.value = 'tasks'
    selectedTaskId.value = taskId
    detail.value = null
    await refreshDetail()
    const currentDetail = detail.value as CvTaskDetail | null
    const taskType = currentDetail?.task.task_type ?? selectedTask.value?.task_type
    if (
      trainingSub.value === 'features' &&
      taskType &&
      !['image_classification', 'semantic_segmentation'].includes(taskType)
    )
      trainingSub.value = 'runs'
  }
  function openView(target: string) {
    if (target === 'models') {
      openModels()
      return
    }
    section.value = 'tasks'
    if (target === 'overview' || target === 'discovery') {
      view.value = 'overview'
      overviewSub.value = 'summary'
    } else if (target === 'search') {
      view.value = 'overview'
      overviewSub.value = 'search'
    } else if (target === 'applicability') {
      view.value = 'overview'
      overviewSub.value = 'applicability'
    } else if (target === 'datasets') {
      view.value = 'datasets'
    } else if (target === 'annotations') {
      view.value = 'annotations'
    } else if (target === 'training') {
      view.value = 'training'
      trainingSub.value = 'runs'
    } else if (target === 'features') {
      view.value = 'training'
      trainingSub.value = 'features'
    } else if (target === 'evaluation' || target === 'register_candidate') {
      view.value = 'evaluation'
    }
  }
  function openModels() {
    section.value = 'models'
    if (layout.value === 'agent') layout.value = 'split'
  }
  function openImageStudies() {
    section.value = 'image-studies'
    layout.value = 'workspace'
  }
  function askAgent(text: string, send = false) {
    if (layout.value === 'workspace') layout.value = 'split'
    pendingAgentPrompt.value = { text, send, nonce: Date.now() + Math.random() }
  }
  function openAnnotationImage(datasetId: string, imageId: string) {
    section.value = 'tasks'
    view.value = 'annotations'
    pendingAnnotationTarget.value = { datasetId, imageId, nonce: Date.now() + Math.random() }
  }
  async function createTask(body: components['schemas']['CvTaskCreate']) {
    const task = unwrap(await api().POST('/api/v1/cv/tasks', { body }))
    allTasks.value = [task, ...allTasks.value.filter((item) => item.id !== task.id)]
    await select(task.id)
    return task
  }
  async function patchTask(id: string, body: components['schemas']['CvTaskUpdate']) {
    const task = unwrap(
      await api().PATCH('/api/v1/cv/tasks/{task_id}', {
        params: { path: { task_id: id } },
        body,
      }),
    )
    allTasks.value = allTasks.value.some((item) => item.id === id)
      ? allTasks.value.map((item) => (item.id === id ? task : item))
      : [task, ...allTasks.value]
    if (task.status === 'archived' && selectedTaskId.value === id) {
      selectedTaskId.value = tasks.value[0]?.id ?? ''
      await refreshDetail()
    }
    return task
  }
  async function restoreTask(id: string) {
    const task = await patchTask(id, { status: 'active' })
    await select(task.id)
    return task
  }
  const idempotency = () => ({ 'Idempotency-Key': crypto.randomUUID() })
  async function importDataset(body: components['schemas']['DatasetImportRequest']) {
    const job = unwrap(
      await api().POST('/api/v1/cv/datasets:import', { body, headers: idempotency() }),
    )
    jobs.value.unshift(job)
    return job
  }
  async function inspectDatasetSource(body: components['schemas']['DatasetInspectRequest']) {
    return unwrap(await api().POST('/api/v1/cv/datasets:inspect', { body }))
  }

  async function projectDatasetSource(path: string) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/project-source', { params: { query: { path } } }),
    )
  }
  async function loadDatasetSamples(
    datasetId: string,
    offset = 0,
    limit = 8,
    signal?: AbortSignal,
  ) {
    const page = unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/samples', {
        params: { path: { dataset_id: datasetId }, query: { offset, limit } },
        signal,
      }),
    )
    if (!signal?.aborted) datasetSamples.value = { ...datasetSamples.value, [datasetId]: page }
    return page
  }
  async function createSnapshot(datasetId: string, annotationRevision?: number) {
    const record = unwrap(
      await api().POST('/api/v1/cv/snapshots', {
        body: { dataset_id: datasetId, annotation_revision: annotationRevision },
      }),
    )
    await refreshDetail()
    return record
  }
  async function createSplit(body: components['schemas']['SplitRequest']) {
    const record = unwrap(await api().POST('/api/v1/cv/splits', { body }))
    await refreshDetail()
    return record
  }
  async function train(body: components['schemas']['TrainingRequest']) {
    const job = unwrap(await api().POST('/api/v1/cv/training', { body, headers: idempotency() }))
    jobs.value.unshift(job)
    await refreshDetail()
    return job
  }
  async function extractFeatures(body: components['schemas']['FeatureRequest']) {
    const job = unwrap(await api().POST('/api/v1/cv/features', { body, headers: idempotency() }))
    jobs.value.unshift(job)
    return job
  }
  async function checkApplicability(body: components['schemas']['ApplicabilityRequest']) {
    const job = unwrap(await api().POST('/api/v1/cv/applicability', { body, headers: idempotency() }))
    jobs.value.unshift(job)
    return job
  }
  async function resume(trainingRunId: string) {
    const job = unwrap(
      await api().POST('/api/v1/cv/training/{training_run_id}:resume', {
        params: { path: { training_run_id: trainingRunId } },
        headers: idempotency(),
      }),
    )
    jobs.value.unshift(job)
    await refreshDetail()
    return job
  }
  async function loadMetrics(trainingRunId: string) {
    metrics.value = {
      ...metrics.value,
      [trainingRunId]: unwrap(
        await api().GET('/api/v1/cv/training/{training_run_id}/metrics', {
          params: { path: { training_run_id: trainingRunId } },
        }),
      ),
    }
  }
  async function evaluate(candidateId: string) {
    const job = unwrap(
      await api().POST('/api/v1/cv/evaluations', {
        body: {
          candidate_id: candidateId,
          conf: 0.25,
          iou: 0.7,
          device: 'auto',
          max_prediction_images: 200,
        },
        headers: idempotency(),
      }),
    )
    jobs.value.unshift(job)
    return job
  }
  async function register(body: components['schemas']['RegisterRequest']) {
    const model = unwrap(
      await api().POST('/api/v1/cv/candidates/{candidate_id}:register', {
        params: { path: { candidate_id: body.candidate_id } },
        body,
      }),
    )
    await Promise.all([refreshDetail(), refreshModels()])
    return model
  }
  async function setDefault(body: components['schemas']['DefaultModelRequest']) {
    const entry = unwrap(await api().POST('/api/v1/cv/models/defaults', { body }))
    await Promise.all([refreshModels(), refreshDetail()])
    return entry
  }
  async function cancelJob(id: string) {
    const job = unwrap(
      await api().POST('/api/v1/cv/jobs/{identifier}:cancel', {
        params: { path: { identifier: id } },
      }),
    )
    const index = jobs.value.findIndex((item) => item.id === id)
    if (index >= 0) jobs.value[index] = job
  }
  async function installRuntime() {
    const job = unwrap(await api().POST('/api/v1/cv/runtime:install', { headers: idempotency() }))
    jobs.value.unshift(job)
    return job
  }
  async function saveHub(body: components['schemas']['HubSettingsUpdate']) {
    hub.value = unwrap(await api().PUT('/api/v1/cv/hub/settings', { body }))
  }
  return {
    tasks,
    archivedTasks,
    selectedTaskId,
    selectedStudyId,
    selectedStudyFile,
    studyNavigation,
    openImageStudies,
    selectedTask,
    detail,
    runtime,
    models,
    defaults,
    hub,
    jobs,
    activeJobs,
    metrics,
    datasetSamples,
    examples,
    section,
    view,
    overviewSub,
    trainingSub,
    layout,
    chartLinked,
    pendingAgentPrompt,
    pendingAnnotationTarget,
    loaded,
    jobFor,
    load,
    stop,
    attach,
    detach,
    select,
    openView,
    openModels,
    askAgent,
    openAnnotationImage,
    refreshTasks,
    refreshDetail,
    refreshRuntime,
    refreshModels,
    refreshJobs,
    refreshState,
    createTask,
    patchTask,
    importDataset,
    inspectDatasetSource,
    projectDatasetSource,
    loadDatasetSamples,
    createSnapshot,
    createSplit,
    train,
    extractFeatures,
    checkApplicability,
    resume,
    loadMetrics,
    evaluate,
    register,
    setDefault,
    cancelJob,
    installRuntime,
    saveHub,
    searchHubModels,
    searchHubDatasets,
    updateReferences,
    refreshExamples,
    installExample,
    deleteTask,
    restoreTask,
    deleteDataset,
    deleteModel,
  }
})
