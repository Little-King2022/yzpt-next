import { confirmAction } from '../app/confirm'
import { defineStore } from 'pinia'
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { showErrorToast } from '../ui/errorToast'
import { api, connect, eventStream, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { History } from '../app/history'
import { t, format } from '../app/i18n'
import { cachedAppearance, normalizeAppearance, type Appearance } from '../app/appearance'
import type { GridError } from '../map/grid'

export type RecordView = components['schemas']['Record']
export type Collection = components['schemas']['PlotCollection']
export type Job = components['schemas']['JobView']
export type ObservationStats = components['schemas']['ObservationStats']
type WorkspaceView = components['schemas']['WorkspaceView']
type WorkspaceBootstrap = components['schemas']['WorkspaceBootstrap']
export type WorkspaceLoadPhase = 'connect' | 'open' | 'close' | 'structure' | 'observation' | 'view'
interface WorkspaceLoad {
  phase: WorkspaceLoadPhase
  name: string
}
export type DocumentType =
  'overview' | 'map' | 'attributes' | 'tasks' | 'catalog' | 'table' | 'phenotyping' | 'modelops'
export type InspectorView =
  | 'project'
  | 'experiment'
  | 'observation'
  | 'layer'
  | 'plotCrop'
  | 'plots'
  | 'plotLayer'
  | 'pending'
  | 'grid'
export type ModelAddin = components['schemas']['ModelAddin']
export interface GridSettings {
  shape: 'rectangle' | 'parallelogram'
  rows: number
  columns: number
  rowGap: number
  columnGap: number
  order: 'row' | 'serpentine'
  boundaryInset: number
  plotInset: number
  rotation: number
  offsetX: number
  offsetY: number
  scaleX: number
  scaleY: number
  skewX: number
  skewY: number
}
export const emptyCollection = (): Collection => ({
  type: 'FeatureCollection',
  crs: 'EPSG:3857',
  features: [],
  revision: 0,
})
export const collectionOnly = (data: Collection): Collection => ({
  type: 'FeatureCollection',
  crs: data.crs,
  features: data.features,
  revision: data.revision,
})
export const dataValue = <T = string>(record: RecordView | null | undefined, key: string) =>
  record?.data[key] as T | undefined
/** Layer-stack id of the digital plot layer, shared with the backend. */
export const PLOT_LAYER = 'plots'
const positionOf = (record: RecordView) => {
  const value = record.data.position
  return typeof value === 'number' ? value : null
}
/** Explorer order: arranged items first by position, then the natural order. */
const byPosition = (natural: (record: RecordView) => string) => (a: RecordView, b: RecordView) => {
  const left = positionOf(a),
    right = positionOf(b)
  if ((left === null) !== (right === null)) return left === null ? 1 : -1
  if (left !== null && right !== null && left !== right) return left - right
  return natural(a).localeCompare(natural(b))
}
const experimentOrder = byPosition(() => '')
const observationOrder = byPosition((record) => String(dataValue(record, 'observed_at') ?? ''))
const layerOrderOf = (record: RecordView) => record.data.style?.order || 0
const sortLayers = (items: RecordView[]) => items.sort((a, b) => layerOrderOf(b) - layerOrderOf(a))

export const useWorkbench = defineStore('workbench', () => {
  const workspace = ref<WorkspaceView>({ path: null, project: null })
  const workspaceLoad = shallowRef<WorkspaceLoad | null>(null)
  const workspaceLoadError = shallowRef<{ name: string; message: string } | null>(null)
  const experiments = ref<RecordView[]>([]),
    observations = ref<RecordView[]>([]),
    sensors = ref<RecordView[]>([]),
    datasets = ref<RecordView[]>([]),
    fields = ref<RecordView[]>([]),
    stats = ref<Record<string, ObservationStats>>({})
  const experimentId = ref(''),
    observationId = ref(''),
    fieldId = ref(''),
    datasetId = ref('')
  const jobs = ref<Job[]>([]),
    connected = ref(false),
    gpu = ref('CPU'),
    gpuAvailable = ref(false)
  const collection = shallowRef<Collection>(emptyCollection()),
    pending = shallowRef<Collection | null>(null),
    pendingThreshold = ref(0)
  const selectedIds = ref<string[]>([]),
    dirty = ref(false),
    historyVersion = ref(0)
  const externalPlotRevision = ref<number | null>(null)
  let history = new History(collection.value)
  let draftTimer: ReturnType<typeof setTimeout> | undefined
  let workspaceTask: Promise<unknown> | undefined
  let streamController: AbortController | undefined
  let jobSubscriptionGeneration = 0
  let hierarchyRequest = 0
  let statsRequest = 0
  let gpuRequest = 0
  let contextRequest = 0
  const jobEventVersions = new Map<string, number>()
  let lifecycle = 0
  const theme = ref<'light' | 'dark'>('light'),
    recent = ref<string[]>([])
  const layout = ref<Record<string, unknown> | null>(null)
  const preferences = ref<Record<string, any>>({})
  const appearance = computed(() => normalizeAppearance(preferences.value.appearance ?? cachedAppearance()))
  const panels = reactive({
    explorer: true,
    inspector: true,
    explorerWidth: 264,
    inspectorWidth: 312,
  })
  const activeDocument = ref<DocumentType | ''>('')
  const mapDocumentVisible = ref(false)
  // Task documents default to full working width; explicit inspection stays
  // local to that document without changing the saved spatial-editing layout.
  const documentInspectors = reactive<Partial<Record<DocumentType, boolean>>>({})
  const isTaskDocument = computed(() =>
    ['phenotyping', 'modelops', 'tasks'].includes(activeDocument.value),
  )
  const inspectorVisible = computed(() => isTaskDocument.value
    ? documentInspectors[activeDocument.value as DocumentType] ?? false
    : panels.inspector,
  )
  const dialog = ref<string | null>(null)
  const mapPick = shallowRef<{
    mode: 'bbox' | 'point'
    accept: (coordinates: number[]) => void
  } | null>(null)
  const overlays = reactive({ plots: true, pending: true, labels: true })
  const inspectorFocus = ref<'auto' | 'layer' | 'plotLayer'>('auto')
  const mapAction = shallowRef<(name: string, params?: unknown) => void>(() => {})
  let pendingDocument: { type: DocumentType; workspace: string | null } | undefined
  const queueDocument = (type: DocumentType) => {
    pendingDocument = { type, workspace: workspace.value.path }
  }
  const openDocument = shallowRef<(type: DocumentType) => void>(queueDocument)
  function registerDocumentHost(open: (type: DocumentType) => void) {
    openDocument.value = open
    const pending = pendingDocument
    pendingDocument = undefined
    if (pending && pending.workspace === workspace.value.path) open(pending.type)
    return () => {
      if (openDocument.value === open) openDocument.value = queueDocument
    }
  }
  const tableDocument = shallowRef<{ id: string; name: string; workspace: string } | null>(null)
  const focusedJobId = ref('')
  watch(
    workspace,
    () => {
      tableDocument.value = null
      focusedJobId.value = ''
      for (const key of Object.keys(documentInspectors)) delete documentInspectors[key as DocumentType]
    },
    { flush: 'sync' },
  )
  const resetLayout = shallowRef<() => void>(() => {})
  const coordinate = ref(''),
    scale = ref(''),
    tool = ref('select'),
    snapping = ref(true)
  const grid = reactive({
    active: false,
    corners: null as number[][] | null,
    clicks: 0,
    count: 0,
    plotLength: 0,
    plotWidth: 0,
    error: '' as GridError | '',
    settings: {
      shape: 'rectangle',
      rows: 4,
      columns: 8,
      rowGap: 0.5,
      columnGap: 0.3,
      order: 'row',
      boundaryInset: 0,
      plotInset: 0,
      rotation: 0,
      offsetX: 0,
      offsetY: 0,
      scaleX: 100,
      scaleY: 100,
      skewX: 0,
      skewY: 0,
    } as GridSettings,
  })
  const vectorStyle = ref({
    mode: 'single',
    field: 'variety',
    color: '#f2b705',
    label: 'name',
  })
  const mapView = ref<Record<string, any>>({})

  const activeDataset = computed(() => datasets.value.find((item) => item.id === datasetId.value))
  const activeObservation = computed(() =>
    observations.value.find((item) => item.id === observationId.value),
  )
  const activeExperiment = computed(() =>
    experiments.value.find((item) => item.id === experimentId.value),
  )
  const observationsByExperiment = computed(() => {
    const groups = new Map<string, RecordView[]>()
    for (const item of observations.value) {
      if (!item.parent_id) continue
      const group = groups.get(item.parent_id)
      if (group) group.push(item)
      else groups.set(item.parent_id, [item])
    }
    for (const group of groups.values()) group.sort(observationOrder)
    return groups
  })
  /** Explorer order of one experiment's observations (analyses keep date order). */
  function orderedObservations(experiment: string) {
    return observationsByExperiment.value.get(experiment) ?? []
  }
  /** Datasets in the layer list; plot crops are listed under their observation instead. */
  const listedDatasets = computed(() =>
    datasets.value.filter((item) => item.data.kind !== 'plot_crop'),
  )
  const plotLayerOrder = computed(() => {
    const value = activeObservation.value?.data.plot_layer_order
    return typeof value === 'number' ? value : null
  })
  /** Top-to-bottom layer stack: listed datasets plus the plot layer, on top until arranged. */
  const layerStack = computed<string[]>(() => {
    const ids = listedDatasets.value.map((item) => item.id),
      order = plotLayerOrder.value
    if (order === null) return [PLOT_LAYER, ...ids]
    const index = listedDatasets.value.findIndex((item) => layerOrderOf(item) < order)
    ids.splice(index < 0 ? ids.length : index, 0, PLOT_LAYER)
    return ids
  })
  const experimentObservations = computed(() =>
    observations.value
      .filter((item) => item.parent_id === experimentId.value)
      .sort((a, b) =>
        String(dataValue(a, 'observed_at')).localeCompare(String(dataValue(b, 'observed_at'))),
      ),
  )
  const running = computed(() =>
    jobs.value.filter((job) => ['queued', 'running'].includes(job.state)),
  )
  const models = ref<ModelAddin[]>([])
  async function loadModels() {
    models.value = unwrap(await api().GET('/api/v1/models'))
  }
  const canUndo = computed(() => {
      void historyVersion.value
      return history.canUndo
    }),
    canRedo = computed(() => {
      void historyVersion.value
      return history.canRedo
    })
  const inspectorView = computed<InspectorView>(() => {
    if (grid.active) return 'grid'
    if (pending.value) return 'pending'
    // The crop list selects plots itself, so it stays in view while they are selected.
    if (inspectorFocus.value === 'layer' && activeDataset.value?.data.kind === 'plot_crop')
      return 'plotCrop'
    if (selectedIds.value.length) return 'plots'
    if (inspectorFocus.value === 'layer' && activeDataset.value) return 'layer'
    if (inspectorFocus.value === 'plotLayer' && observationId.value) return 'plotLayer'
    if (observationId.value) return 'observation'
    if (experimentId.value) return 'experiment'
    return 'project'
  })

  async function perform<T>(action: () => Promise<T>): Promise<T | undefined> {
    try {
      return await action()
    } catch (error) {
      showErrorToast(error instanceof Error ? error.message : t('error'), error)
    }
  }
  async function refreshGpu() {
    const request = ++gpuRequest
    const health = unwrap(await api().GET('/health'))
    if (request !== gpuRequest || !connected.value) return
    const device = String(health.gpu.device || 'CPU')
    gpu.value = device
    gpuAvailable.value = Boolean(health.gpu.available ?? !/^cpu$/i.test(device))
  }
  function applySettings(settings: components['schemas']['SettingsView']) {
    theme.value = settings.theme || 'light'
    void window.yzpt?.app.theme(theme.value)
    recent.value = settings.recent || []
    layout.value = settings.layout || null
    preferences.value = settings.preferences || {}
    Object.assign(panels, preferences.value.panels || {})
    if (preferences.value.grid) Object.assign(grid.settings, preferences.value.grid)
  }
  function loadPhase(phase: WorkspaceLoadPhase, name = workspaceLoad.value?.name ?? '') {
    workspaceLoad.value = { phase, name }
  }
  function loadFailed(error: unknown) {
    workspaceLoadError.value = {
      name: workspaceLoad.value?.name ?? '',
      message: error instanceof Error ? error.message : t('error'),
    }
  }
  async function duringWorkspaceLoad<T>(
    phase: WorkspaceLoadPhase,
    action: () => Promise<T>,
    name = '',
  ) {
    if (workspaceLoad.value) return
    workspaceLoadError.value = null
    loadPhase(phase, name)
    const task = Promise.resolve().then(action)
    workspaceTask = task
    try {
      return await task
    } finally {
      workspaceTask = undefined
      workspaceLoad.value = null
    }
  }
  async function initialize() {
    if (!connected.value) await workspaceTask?.catch(() => undefined)
    const bootstrap = await duringWorkspaceLoad('connect', async () => {
      try {
        await connect()
        loadPhase('structure')
        const [settings, context] = await Promise.all([
          api().GET('/api/v1/settings'),
          api().GET('/api/v1/workspace/bootstrap'),
        ])
        applySettings(unwrap(settings))
        const result = unwrap(context)
        await restoreWorkspace(result, true)
        connected.value = true
        return result
      } catch (error) {
        loadFailed(error)
      }
    })
    if (!bootstrap) return
    const details = subscribeWorkspace(bootstrap.cursor)
    void refreshGpu().catch(() => undefined)
    return { details }
  }
  function stopJobSubscription() {
    jobSubscriptionGeneration++
    streamController?.abort()
    streamController = undefined
    jobEventVersions.clear()
  }
  function subscribeWorkspace(cursor: number) {
    if (!workspace.value.path) return
    return Promise.all([perform(() => subscribeJobs(cursor)), perform(refreshStats)])
  }
  async function subscribeJobs(bootstrapCursor: number) {
    stopJobSubscription()
    const generation = jobSubscriptionGeneration
    const currentWorkspace = workspace.value
    const response = await api().GET('/api/v1/jobs/snapshot')
    if (generation !== jobSubscriptionGeneration || currentWorkspace !== workspace.value) return
    const snapshot = unwrap(response)
    if (snapshot.path !== currentWorkspace.path) {
      void initialize()
      return
    }
    jobs.value = snapshot.jobs
    const cursor = snapshot.cursor
    streamController = new AbortController()
    void eventStream(
      (event) => {
        if (generation !== jobSubscriptionGeneration) return
        if (event.event === 'workspace.changed') {
          if (connected.value && !workspaceLoad.value) void initialize()
          return
        }
        if (
          event.event === 'domain.changed' &&
          (event.data as { operation?: string }).operation === 'hierarchy.changed'
        ) {
          void perform(refreshHierarchy)
          return
        }
        if (event.event === 'domain.changed') {
          const { operation, observation_id } = event.data as {
            operation?: string
            observation_id?: string
          }
          if (operation === 'dataset.rename' && observation_id === observationId.value)
            void perform(refreshData)
          // Agent or another window restacked layers; the plot slot lives on the observation.
          if (
            (operation === 'layer.order' || operation === 'dataset.order') &&
            observation_id === observationId.value
          )
            void perform(async () => {
              await refreshData()
              await refreshHierarchy()
            })
          return
        }
        if (!event.event.startsWith('job.')) return
        const job = event.data as Job
        const eventId = Number(event.id)
        if (!job.id || !Number.isSafeInteger(eventId)) return
        if (eventId <= cursor) {
          // The job snapshot can already contain work published after the tree was read.
          if (event.event === 'job.finished' && job.state === 'succeeded') void finished(job)
          return
        }
        if (eventId <= (jobEventVersions.get(job.id) ?? cursor)) return
        jobEventVersions.set(job.id, eventId)
        acceptJobEvent(event.event, job)
      },
      streamController.signal,
      String(Math.min(bootstrapCursor, cursor)),
      `/api/v1/events?workspace_epoch=${encodeURIComponent(snapshot.workspace_epoch)}`,
    )
  }
  function acceptJobEvent(event: string, job: Job) {
    if (!job.id) return
    const index = jobs.value.findIndex((item) => item.id === job.id)
    const current = jobs.value[index]
    if (
      current &&
      ['succeeded', 'failed', 'cancelled'].includes(current.state) &&
      ['queued', 'running'].includes(job.state)
    )
      return
    const freshFinish = !current || current.state !== job.state
    if (index >= 0) jobs.value[index] = job
    else jobs.value.push(job)
    if (freshFinish && event === 'job.finished') void finished(job)
  }
  async function finished(job: Job) {
    if (job.state === 'failed') {
      showErrorToast(`${job.title} · ${job.message}`)
      return
    }
    if (job.state !== 'succeeded') return
    await perform(async () => {
      const generation = lifecycle
      const ownObservation = job.params.observation_id === observationId.value
      if (job.result?.dataset || job.result?.datasets?.length) {
        await refreshData()
        await refreshStats()
        if (generation !== lifecycle) return
        // The first image fills an empty observation; later results remain unselected.
        if (
          job.type === 'import' &&
          ownObservation &&
          job.params.observation_id === observationId.value &&
          !datasetId.value &&
          job.result.dataset_id
        ) {
          datasetId.value = job.result.dataset_id
          mapAction.value('extent')
        }
        const cropId = job.params.tool === 'plot_split' ? job.result.dataset_ids?.[0] : undefined
        if (cropId) {
          const count = (job.result.datasets?.[0] as { meta?: { count?: number } } | undefined)
            ?.meta?.count
          ElMessage.success(format('plotSplitDone', count ?? 0))
        }
      }
      if (
        job.result?.pending &&
        ownObservation &&
        generation === lifecycle &&
        job.params.observation_id === observationId.value
      ) {
        pending.value = job.result.pending as Collection
        pendingThreshold.value = 0
      }
      if (job.type === 'vector_export') ElMessage.success(t('exported'))
    })
  }
  async function restoreWorkspace(bootstrap: WorkspaceBootstrap, reconnect = false) {
    const { path, project, view_state: state } = bootstrap
    loadPhase('structure', project?.name)
    const observation = bootstrap.observations.find((item) => item.id === state.observation_id)
    const preserveContext =
      reconnect &&
      path === workspace.value.path &&
      observation &&
      observation.id === observationId.value &&
      (dirty.value || pending.value)
    let plots: Awaited<ReturnType<typeof choosePlotState>> | undefined
    if (observation?.parent_id && !preserveContext) {
      loadPhase('observation')
      plots = await choosePlotState(await readPlotState(observation.id))
    }
    stopJobSubscription()
    if (!preserveContext) resetProject()
    workspace.value = { path, project }
    experiments.value = bootstrap.experiments.sort(experimentOrder)
    observations.value = bootstrap.observations
    sensors.value = bootstrap.sensors
    stats.value = {}
    jobs.value = []
    if (state.vector_style && Object.keys(state.vector_style).length)
      Object.assign(vectorStyle.value, state.vector_style)
    // 0.1 default (dark green) is barely visible over vegetation.
    if (vectorStyle.value.color === '#20866a') vectorStyle.value.color = '#f2b705'
    if (observation?.parent_id) {
      const preferred = bootstrap.datasets.some((item) => item.id === state.dataset_id)
        ? state.dataset_id
        : bootstrap.preview_dataset_id
      if (plots) {
        applyObservation(
          observation.id,
          observation.parent_id,
          bootstrap.fields,
          bootstrap.datasets,
          plots,
          preferred,
        )
      } else {
        // Preserve a live draft across backend reconnection, while refreshing its layer records.
        datasets.value = sortLayers(bootstrap.datasets)
        fields.value = bootstrap.fields
      }
      mapView.value = state.map_view || {}
      mapAction.value('restoreView')
    } else if (experiments.value.length === 1) {
      experimentId.value = experiments.value[0].id
    }
  }
  async function refresh() {
    await Promise.all([refreshHierarchy(), refreshData()])
  }
  async function refreshHierarchy() {
    if (!workspace.value.path) return
    const currentWorkspace = workspace.value,
      request = ++hierarchyRequest
    const [exps, obs, profiles] = await Promise.all([
      api().GET('/api/v1/experiments'),
      api().GET('/api/v1/observations'),
      api().GET('/api/v1/sensors'),
      refreshStats(),
    ])
    if (currentWorkspace !== workspace.value || request !== hierarchyRequest) return
    experiments.value = unwrap(exps).sort(experimentOrder)
    observations.value = unwrap(obs)
    sensors.value = unwrap(profiles)
  }
  async function refreshStats() {
    if (!workspace.value.path) return
    const currentWorkspace = workspace.value,
      request = ++statsRequest
    const response = await api().GET('/api/v1/observation-stats')
    if (currentWorkspace !== workspace.value || request !== statsRequest) return
    const items = unwrap(response)
    stats.value = Object.fromEntries(items.map((item) => [item.observation_id, item]))
  }
  async function persistView() {
    if (!workspace.value.path || !connected.value || workspaceLoad.value || workspaceLoadError.value)
      return
    unwrap(
      await api().PUT('/api/v1/view-state', {
        body: {
          observation_id: observationId.value,
          dataset_id: datasetId.value,
          vector_style: vectorStyle.value,
          map_view: mapView.value,
        },
      }),
    )
  }
  async function savePreferences(patch: Record<string, unknown>) {
    preferences.value = { ...preferences.value, ...patch }
    if (connected.value)
      unwrap(await api().PUT('/api/v1/settings', { body: { preferences: preferences.value } }))
  }
  function persistPanels() {
    void perform(() => savePreferences({ panels: { ...panels } }))
  }
  async function refreshData() {
    if (!observationId.value) {
      datasets.value = []
      return
    }
    const id = observationId.value,
      generation = lifecycle
    const result = unwrap(
      await api().GET('/api/v1/datasets', { params: { query: { observation_id: id } } }),
    )
    if (generation !== lifecycle || id !== observationId.value) return
    datasets.value = sortLayers(result)
  }
  async function allowLeave(current = () => true) {
    if (!current()) return false
    if (!dirty.value && !pending.value) return true
    try {
      await confirmAction(t('discardEdits'), t('unsaved'), {
        confirmButtonText: t('discard'),
        cancelButtonText: t('cancel'),
        type: 'warning',
      })
    } catch {
      return false
    }
    if (!current()) return false
    if (observationId.value && dirty.value) {
      const previous = collectionOnly(
        unwrap(
          await api().GET('/api/v1/plots', {
            params: { query: { observation_id: observationId.value } },
          }),
        ),
      )
      if (!current()) return false
      unwrap(
        await api().PUT('/api/v1/drafts/{observation_id}', {
          params: { path: { observation_id: observationId.value } },
          body: { collection: previous },
        }),
      )
      if (!current()) return false
      clearTimeout(draftTimer)
      collection.value = previous
      dirty.value = false
      resetHistory()
    }
    pending.value = null
    return true
  }
  function resetHistory() {
    history = new History(collection.value)
    historyVersion.value++
  }
  function stopTools() {
    mapPick.value = null
    grid.active = false
    grid.corners = null
    grid.clicks = 0
    grid.count = 0
    grid.error = ''
    tool.value = 'select'
  }
  function resetObservationState() {
    externalPlotRevision.value = null
    dialog.value = null
    lifecycle++
    clearTimeout(draftTimer)
    stopTools()
    observationId.value = ''
    fieldId.value = ''
    datasetId.value = ''
    fields.value = []
    datasets.value = []
    mapView.value = {}
    pending.value = null
    selectedIds.value = []
    dirty.value = false
    inspectorFocus.value = 'auto'
    collection.value = emptyCollection()
    resetHistory()
  }
  function resetProject() {
    resetObservationState()
    experimentId.value = ''
  }
  function readPlotState(id: string) {
    return Promise.all([
      api().GET('/api/v1/plots', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: id } },
      }),
    ])
  }
  async function choosePlotState([plotResult, draftResult]: Awaited<ReturnType<typeof readPlotState>>) {
    const saved = collectionOnly(unwrap(plotResult))
    const draft = unwrap(draftResult)
    if (draft && JSON.stringify(draft.features) !== JSON.stringify(saved.features)) {
      try {
        const title = t('draft'), message = t('draftFound')
        const restore = t('restoreDraft'), discard = t('discard')
        const choice = await window.yzpt?.app.restoreStartupDraft?.(title, message, restore, discard)
        if (choice == null)
          await confirmAction(message, title, { confirmButtonText: restore, cancelButtonText: discard })
        if (choice !== false) return { collection: collectionOnly(draft), dirty: true }
      } catch {
        // Declining the restore leaves the destination draft available on a later visit.
      }
    }
    return { collection: saved, dirty: false }
  }
  function applyObservation(
    id: string,
    experiment: string,
    nextFields: RecordView[],
    nextDatasets: RecordView[],
    plots: Awaited<ReturnType<typeof choosePlotState>>,
    preferredDataset?: string | null,
  ) {
    observationId.value = id
    experimentId.value = experiment
    fields.value = nextFields
    fieldId.value = nextFields[0]?.id || ''
    datasets.value = sortLayers(nextDatasets)
    collection.value = plots.collection
    dirty.value = plots.dirty
    resetHistory()
    datasetId.value =
      datasets.value.find((item) => item.id === preferredDataset)?.id ??
      datasets.value.find((item) => item.data.kind === 'raster')?.id ??
      ''
  }
  async function switchObservation(id: string, guard = () => true) {
    const request = ++contextRequest
    if (!guard() || workspaceLoad.value || workspaceLoadError.value) return false
    if (id === observationId.value) return true
    const generation = lifecycle
    const current = () =>
      request === contextRequest && generation === lifecycle && !workspaceLoad.value && guard()
    const experiment = observations.value.find((item) => item.id === id)?.parent_id
    if (!experiment) throw new Error(t('classicTargetUnavailable'))
    const [plotState, fieldResult, datasetResult] = await Promise.all([
      readPlotState(id),
      api().GET('/api/v1/fields', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/datasets', { params: { query: { observation_id: id } } }),
    ])
    if (!current()) return false
    const nextFields = unwrap(fieldResult)
    const nextDatasets = unwrap(datasetResult)
    const plots = await choosePlotState(plotState)
    if (!(await allowLeave(current)) || !current()) return false
    resetObservationState()
    const committed = lifecycle
    applyObservation(
      id,
      experiment,
      nextFields,
      nextDatasets,
      plots,
      stats.value[id]?.thumbnail_dataset_id,
    )
    void perform(persistView)
    return guard() && committed === lifecycle
  }
  async function openObservation(id: string) {
    if (await switchObservation(id)) openDocument.value('map')
  }
  async function selectExperiment(id: string, guard = () => true, show = true) {
    const request = ++contextRequest
    const generation = lifecycle
    const current = () =>
      request === contextRequest && generation === lifecycle && canChangeWorkspace() && guard()
    if (!current()) return false
    if (experimentId.value === id && !observationId.value) return true
    if (!(await allowLeave(current)) || !current()) return false
    resetProject()
    experimentId.value = id
    void perform(persistView)
    if (show) openDocument.value('overview')
    return true
  }
  async function ensureField(crs = collection.value.crs) {
    if (fieldId.value) return
    const record = unwrap(
      await api().POST('/api/v1/fields', {
        body: { observation_id: observationId.value, name: t('field'), crs },
      }),
    )
    fields.value.push(record)
    fieldId.value = record.id
  }
  function rememberRecent(path: string) {
    recent.value = [path, ...recent.value.filter((item) => item !== path)].slice(0, 10)
  }
  async function loadNewWorkspace(action: () => Promise<WorkspaceView>, name = '') {
    const bootstrap = await duringWorkspaceLoad(
      'open',
      async () => {
        const target = await action()
        stopJobSubscription()
        dialog.value = null
        loadPhase('structure', target.project?.name)
        try {
          const result = unwrap(await api().GET('/api/v1/workspace/bootstrap'))
          if (result.path !== target.path) throw new Error(t('workspaceChanged'))
          await restoreWorkspace(result)
          return result
        } catch (error) {
          loadFailed(error)
        }
      },
      name,
    )
    if (bootstrap) void subscribeWorkspace(bootstrap.cursor)
    return bootstrap
  }
  const canChangeWorkspace = () => !workspaceLoad.value && !workspaceLoadError.value
  const leaveWorkspace = () => allowLeave(canChangeWorkspace)
  async function newWorkspace(body: components['schemas']['WorkspaceCreate']) {
    if (!(await leaveWorkspace())) return
    const result = await loadNewWorkspace(
      async () => unwrap(await api().POST('/api/v1/workspace/create', { body })),
      body.name,
    )
    if (result?.path) rememberRecent(result.path)
  }
  async function openWorkspacePath(path: string, recentEntry = false) {
    const result = await loadNewWorkspace(
      async () => {
        const selected = recentEntry ? await window.yzpt.dialogs.recent(path) : path
        return unwrap(
          await api().POST('/api/v1/workspace/open', { body: { path: selected, mode: 'selected' } }),
        )
      },
      path.split(/[\\/]/).filter(Boolean).at(-1) ?? path,
    )
    if (result?.path) rememberRecent(result.path)
  }
  async function openWorkspace() {
    if (!(await leaveWorkspace())) return
    const paths = await window.yzpt.dialogs.open('directory')
    if (paths[0] && canChangeWorkspace()) await openWorkspacePath(paths[0])
  }
  async function openRecentWorkspace(path: string) {
    if (!(await leaveWorkspace())) return
    await openWorkspacePath(path, true)
  }
  async function closeWorkspace() {
    if (!(await leaveWorkspace())) return
    await duringWorkspaceLoad(
      'close',
      async () => {
        unwrap(await api().POST('/api/v1/workspace/close'))
        stopJobSubscription()
        resetProject()
        workspace.value = { path: null, project: null }
        experiments.value = []
        observations.value = []
        sensors.value = []
        stats.value = {}
        jobs.value = []
      },
      workspace.value.project?.name,
    )
  }
  async function transitionWorkspace(action: () => Promise<WorkspaceView>): Promise<boolean> {
    if (!(await leaveWorkspace()) || !(await loadNewWorkspace(action))) return false
    const current = workspace.value
    const settings = unwrap(await api().GET('/api/v1/settings'))
    if (current === workspace.value) recent.value = settings.recent || []
    return true
  }
  function edited(next: Collection) {
    collection.value = history.push(structuredClone(collectionOnly(next)))
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
  }
  async function flushDraft() {
    clearTimeout(draftTimer)
    if (!observationId.value || !dirty.value) return
    unwrap(
      await api().PUT('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: observationId.value } },
        body: { collection: collectionOnly(collection.value) },
      }),
    )
  }
  async function syncSavedPlots(id: string, revision: number) {
    if (id !== observationId.value || revision <= collection.value.revision) return
    if (dirty.value || pending.value) {
      externalPlotRevision.value = revision
      return
    }
    const generation = lifecycle
    const result = unwrap(
      await api().GET('/api/v1/plots', { params: { query: { observation_id: id } } }),
    )
    if (generation !== lifecycle || id !== observationId.value) return
    if (result.revision <= collection.value.revision) return
    if (dirty.value || pending.value) {
      externalPlotRevision.value = result.revision
      return
    }
    collection.value = history.push(collectionOnly(result))
    historyVersion.value++
    externalPlotRevision.value = null
    await refreshStats()
  }
  function scheduleDraft() {
    clearTimeout(draftTimer)
    const id = observationId.value,
      generation = lifecycle
    draftTimer = setTimeout(() => {
      if (id && generation === lifecycle)
        void perform(async () => {
          unwrap(
            await api().PUT('/api/v1/drafts/{observation_id}', {
              params: { path: { observation_id: id } },
              body: { collection: collection.value },
            }),
          )
        })
    }, 750)
  }
  function undo() {
    const revision = collection.value.revision
    collection.value = history.undo()
    collection.value.revision = revision
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
  }
  function redo() {
    const revision = collection.value.revision
    collection.value = history.redo()
    collection.value.revision = revision
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
  }
  async function savePlots(ignoreOverlaps = false, recode?: Record<string, number>): Promise<void> {
    await ensureField()
    const result = await api().POST('/api/v1/plots:batch', {
      body: {
        ...collectionOnly(collection.value),
        observation_id: observationId.value,
        field_id: fieldId.value,
        ignore_overlaps: ignoreOverlaps,
        recode,
      },
    })
    if (result.error) {
      const error = result.error as Partial<components['schemas']['Problem']>
      if (error.code === 'overlapping_plots') {
        try {
          await confirmAction(error.title || t('overlapConfirm'), t('overlapConfirm'), {
            type: 'warning',
            confirmButtonText: t('save'),
            cancelButtonText: t('cancel'),
          })
        } catch {
          return
        }
        return savePlots(true, recode)
      }
    }
    collection.value = collectionOnly(unwrap(result))
    externalPlotRevision.value = null
    resetHistory()
    dirty.value = false
    clearTimeout(draftTimer)
    unwrap(
      await api().PUT('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: observationId.value } },
        body: { collection: collection.value },
      }),
    )
    await refreshStats()
    ElMessage.success(format('savedPlots', collection.value.features.length))
  }
  async function importPaths(
    paths: string[],
    kind: 'raster' | 'table' | 'pointcloud',
    target = observationId.value,
  ) {
    for (const path of paths)
      unwrap(
        await api().POST('/api/v1/datasets:import', {
          body: { path, kind, observation_id: target },
        }),
      )
  }
  async function importData(kind: 'raster' | 'table' | 'pointcloud') {
    const paths = await window.yzpt.dialogs.open(kind, true)
    await importPaths(paths, kind)
  }
  async function importPlots() {
    const paths = await window.yzpt.dialogs.open('vector')
    if (paths[0])
      unwrap(
        await api().POST('/api/v1/plots:import', {
          body: { path: paths[0], observation_id: observationId.value },
        }),
      )
  }
  async function applyPlots(sourceId: string, targetId = observationId.value) {
    const result = unwrap(
      await api().POST('/api/v1/plots:apply', {
        body: { source_observation_id: sourceId, target_observation_id: targetId },
      }),
    )
    if (targetId === observationId.value) {
      collection.value = collectionOnly(result)
      fields.value = unwrap(
        await api().GET('/api/v1/fields', { params: { query: { observation_id: targetId } } }),
      )
      fieldId.value = fields.value[0]?.id || ''
      dirty.value = false
      resetHistory()
    }
    await refreshStats()
  }
  /** Latest earlier observation of the same experiment that already has plots. */
  function layoutSource(experiment = experimentId.value, except = '') {
    return observations.value
      .filter(
        (item) =>
          item.parent_id === experiment &&
          item.id !== except &&
          (stats.value[item.id]?.plots || 0) > 0,
      )
      .sort((a, b) =>
        String(dataValue(b, 'observed_at')).localeCompare(String(dataValue(a, 'observed_at'))),
      )[0]
  }
  async function confirmDelete(kind: 'experiment' | 'observation', record: RecordView) {
    const preview = unwrap(
      kind === 'experiment'
        ? await api().GET('/api/v1/experiments/{identifier}/delete-preview', {
            params: { path: { identifier: record.id } },
          })
        : await api().GET('/api/v1/observations/{identifier}/delete-preview', {
            params: { path: { identifier: record.id } },
          }),
    )
    const parts = [
      kind === 'experiment' && preview.observations
        ? format('countObservations', preview.observations)
        : '',
      preview.plots ? format('countPlots', preview.plots) : '',
      preview.datasets ? format('countDatasets', preview.datasets) : '',
    ].filter(Boolean)
    try {
      await confirmAction(
        parts.length ? `${t('includes')} ${parts.join(' · ')}` : record.name,
        `${t('remove')}「${record.name}」`,
        {
          type: 'warning',
          confirmButtonText: t('remove'),
          cancelButtonText: t('cancel'),
          confirmButtonClass: 'el-button--danger',
        },
      )
    } catch {
      return
    }
    if (
      (kind === 'experiment' && record.id === experimentId.value) ||
      record.id === observationId.value
    ) {
      dirty.value = false
      pending.value = null
      resetProject()
      if (kind === 'observation') experimentId.value = record.parent_id || ''
    }
    unwrap(
      kind === 'experiment'
        ? await api().DELETE('/api/v1/experiments/{identifier}', {
            params: { path: { identifier: record.id }, query: { cascade: true } },
          })
        : await api().DELETE('/api/v1/observations/{identifier}', {
            params: { path: { identifier: record.id }, query: { cascade: true } },
          }),
    )
    await refresh()
    await persistView()
    ElMessage.success(`${t('removed')}「${record.name}」`)
  }
  async function updateDataset(
    record: RecordView,
    change: { name?: string; style?: Record<string, unknown> },
  ) {
    unwrap(
      await api().PUT('/api/v1/datasets/{identifier}', {
        params: { path: { identifier: record.id } },
        body: {
          name: change.name ?? record.name,
          style: { ...record.data.style, ...(change.style || {}) },
        },
      }),
    )
    await refreshData()
  }
  async function arrangeExperiments(ids: string[] | null) {
    if (ids) {
      const rank = new Map(ids.map((id, index) => [id, index]))
      experiments.value = experiments.value
        .map((item) => ({ ...item, data: { ...item.data, position: rank.get(item.id) } }))
        .sort(experimentOrder)
    }
    try {
      unwrap(await api().POST('/api/v1/experiments:arrange', { body: { experiment_ids: ids } }))
    } finally {
      await refreshHierarchy()
    }
  }
  /** Explorer order of one experiment's observations; `null` restores date order. */
  async function arrangeObservations(experiment: string, ids: string[] | null) {
    const rank = new Map((ids ?? []).map((id, index) => [id, index]))
    observations.value = observations.value.map((item) => {
      if (item.parent_id !== experiment) return item
      const data = { ...item.data }
      if (ids) data.position = rank.get(item.id)
      else delete data.position
      return { ...item, data }
    })
    try {
      unwrap(
        await api().POST('/api/v1/observations:arrange', {
          body: { experiment_id: experiment, observation_ids: ids },
        }),
      )
    } finally {
      await refreshHierarchy()
    }
  }
  /** Complete top-to-bottom layer order of the open observation, including `PLOT_LAYER`. */
  async function arrangeLayers(ids: string[]) {
    const observation = observationId.value
    if (!observation) return
    // Mirror the backend's order values so the list and the map restack at once.
    const orders = new Map(ids.map((id, index) => [id, ids.length - index]))
    datasets.value = sortLayers(
      datasets.value.map((item) =>
        orders.has(item.id)
          ? {
              ...item,
              data: { ...item.data, style: { ...item.data.style!, order: orders.get(item.id)! } },
            }
          : item,
      ),
    )
    observations.value = observations.value.map((item) =>
      item.id === observation
        ? { ...item, data: { ...item.data, plot_layer_order: orders.get(PLOT_LAYER) } }
        : item,
    )
    try {
      unwrap(
        await api().POST('/api/v1/observations/{identifier}/layers:arrange', {
          params: { path: { identifier: observation } },
          body: { layer_ids: ids },
        }),
      )
    } finally {
      await refreshData()
      await refreshHierarchy()
    }
  }
  async function toggleTheme() {
    theme.value = theme.value === 'light' ? 'dark' : 'light'
    await window.yzpt.app.theme(theme.value)
    unwrap(await api().PUT('/api/v1/settings', { body: { theme: theme.value } }))
  }
  async function setAppearance(patch: Partial<Appearance>) {
    const base = appearance.value
    const next = normalizeAppearance({
      ...base,
      ...patch,
      composerGlass: patch.composerGlass
        ? { ...base.composerGlass, ...patch.composerGlass }
        : base.composerGlass,
    })
    await savePreferences({ appearance: next })
  }
  function togglePanel(name: 'explorer' | 'inspector') {
    if (name === 'inspector' && isTaskDocument.value) {
      documentInspectors[activeDocument.value as DocumentType] = !inspectorVisible.value
      return
    }
    panels[name] = !panels[name]
    persistPanels()
  }
  function dispose() {
    stopJobSubscription()
    gpuRequest++
    clearTimeout(draftTimer)
  }
  return {
    workspace,
    workspaceLoad,
    workspaceLoadError,
    experiments,
    observations,
    sensors,
    datasets,
    fields,
    stats,
    experimentId,
    observationId,
    fieldId,
    datasetId,
    jobs,
    acceptJobEvent,
    connected,
    gpu,
    gpuAvailable,
    collection,
    pending,
    pendingThreshold,
    selectedIds,
    dirty,
    externalPlotRevision,
    flushDraft,
    syncSavedPlots,
    theme,
    recent,
    layout,
    preferences,
    appearance,
    panels,
    activeDocument,
    mapDocumentVisible,
    inspectorVisible,
    dialog,
    mapPick,
    overlays,
    inspectorFocus,
    inspectorView,
    tool,
    snapping,
    grid,
    vectorStyle,
    mapAction,
    openDocument,
    registerDocumentHost,
    tableDocument,
    focusedJobId,
    resetLayout,
    coordinate,
    scale,
    activeDataset,
    activeObservation,
    activeExperiment,
    experimentObservations,
    orderedObservations,
    listedDatasets,
    layerStack,
    arrangeExperiments,
    arrangeObservations,
    arrangeLayers,
    running,
    models,
    loadModels,
    canUndo,
    canRedo,
    perform,
    initialize,
    refresh,
    refreshHierarchy,
    refreshData,
    refreshStats,
    switchObservation,
    openObservation,
    selectExperiment,
    ensureField,
    newWorkspace,
    openWorkspace,
    closeWorkspace,
    transitionWorkspace,
    openRecentWorkspace,
    edited,
    undo,
    redo,
    savePlots,
    importPaths,
    importData,
    importPlots,
    applyPlots,
    layoutSource,
    confirmDelete,
    updateDataset,
    toggleTheme,
    setAppearance,
    togglePanel,
    persistPanels,
    savePreferences,
    stopTools,
    dispose,
    allowLeave,
    mapView,
    persistView,
  }
})
