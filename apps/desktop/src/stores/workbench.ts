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
  const workspace = ref<components['schemas']['WorkspaceView']>({ path: null, project: null })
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
  let streamController: AbortController | undefined
  let jobSubscriptionGeneration = 0
  let hierarchyRequest = 0
  let contextRequest = 0
  const jobEventVersions = new Map<string, number>()
  let lifecycle = 0
  const theme = ref<'light' | 'dark'>('light'),
    recent = ref<string[]>([])
  const layout = ref<Record<string, unknown> | null>(null)
  const preferences = ref<Record<string, any>>({})
  const panels = reactive({
    explorer: true,
    inspector: true,
    explorerWidth: 264,
    inspectorWidth: 312,
  })
  const dialog = ref<string | null>(null)
  const mapPick = shallowRef<{
    mode: 'bbox' | 'point'
    accept: (coordinates: number[]) => void
  } | null>(null)
  const overlays = reactive({ plots: true, pending: true, labels: true })
  const inspectorFocus = ref<'auto' | 'layer' | 'plotLayer'>('auto')
  const mapAction = shallowRef<(name: string, params?: unknown) => void>(() => {})
  const openDocument = shallowRef<(type: DocumentType) => void>(() => {})
  const tableDocument = shallowRef<{ id: string; name: string; workspace: string } | null>(null)
  const focusedJobId = ref('')
  watch(
    workspace,
    () => {
      tableDocument.value = null
      focusedJobId.value = ''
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
  /** Explorer order of one experiment's observations (analyses keep date order). */
  function orderedObservations(experiment: string) {
    return observations.value.filter((item) => item.parent_id === experiment).sort(observationOrder)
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
      showErrorToast(error instanceof Error ? error.message : t('error'))
    }
  }
  async function initialize() {
    await connect()
    const health = unwrap(await api().GET('/health'))
    connected.value = true
    const device = String(health.gpu.device || 'CPU')
    gpu.value = device
    gpuAvailable.value = Boolean(health.gpu.available ?? !/^cpu$/i.test(device))
    const settings = unwrap(await api().GET('/api/v1/settings'))
    theme.value = settings.theme || 'light'
    await window.yzpt?.app.theme(theme.value)
    recent.value = settings.recent || []
    layout.value = settings.layout || null
    preferences.value = settings.preferences || {}
    Object.assign(panels, preferences.value.panels || {})
    if (preferences.value.grid) Object.assign(grid.settings, preferences.value.grid)
    workspace.value = unwrap(await api().GET('/api/v1/workspace'))
    if (workspace.value.path) await restoreWorkspace()
    await subscribeJobs()
  }
  async function subscribeJobs() {
    const generation = ++jobSubscriptionGeneration
    streamController?.abort()
    let cursor = 0
    jobEventVersions.clear()
    if (workspace.value.path) {
      const snapshot = unwrap(await api().GET('/api/v1/agent/snapshot'))
      if (generation !== jobSubscriptionGeneration) return
      jobs.value = snapshot.jobs
      cursor = snapshot.cursor
      for (const job of snapshot.jobs) jobEventVersions.set(job.id, cursor)
      await refreshHierarchy()
      if (generation !== jobSubscriptionGeneration) return
    }
    streamController = new AbortController()
    void eventStream(
      (event) => {
        if (generation !== jobSubscriptionGeneration) return
        if (event.event === 'workspace.changed') {
          void perform(subscribeJobs)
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
        if (
          !job.id ||
          !Number.isSafeInteger(eventId) ||
          eventId <= (jobEventVersions.get(job.id) ?? cursor)
        )
          return
        jobEventVersions.set(job.id, eventId)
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
        if (freshFinish && event.event === 'job.finished') void finished(job)
      },
      streamController.signal,
      String(cursor),
    )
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
  async function restoreWorkspace() {
    await refresh()
    const state = unwrap(await api().GET('/api/v1/view-state'))
    if (state.vector_style && Object.keys(state.vector_style).length)
      Object.assign(vectorStyle.value, state.vector_style)
    // 0.1 default (dark green) is barely visible over vegetation.
    if (vectorStyle.value.color === '#20866a') vectorStyle.value.color = '#f2b705'
    if (state.observation_id && observations.value.some((item) => item.id === state.observation_id))
      await switchObservation(state.observation_id)
    else if (experiments.value.length === 1) experimentId.value = experiments.value[0].id
    if (datasets.value.some((item) => item.id === state.dataset_id))
      datasetId.value = state.dataset_id || ''
    // switchObservation clears the previous camera; restore only after it finishes.
    mapView.value = state.map_view || {}
    mapAction.value('restoreView')
  }
  async function refresh() {
    await refreshHierarchy()
    jobs.value = unwrap(await api().GET('/api/v1/jobs'))
    await refreshData()
  }
  async function refreshHierarchy() {
    if (!workspace.value.path) return
    const currentWorkspace = workspace.value,
      request = ++hierarchyRequest
    const [exps, obs, profiles] = await Promise.all([
      api().GET('/api/v1/experiments'),
      api().GET('/api/v1/observations'),
      api().GET('/api/v1/sensors'),
    ])
    if (currentWorkspace !== workspace.value || request !== hierarchyRequest) return
    experiments.value = unwrap(exps).sort(experimentOrder)
    observations.value = unwrap(obs)
    sensors.value = unwrap(profiles)
    await refreshStats()
  }
  async function refreshStats() {
    if (!workspace.value.path) return
    const currentWorkspace = workspace.value
    const items = unwrap(await api().GET('/api/v1/observation-stats'))
    if (currentWorkspace !== workspace.value) return
    stats.value = Object.fromEntries(items.map((item) => [item.observation_id, item]))
  }
  async function persistView() {
    if (!workspace.value.path || !connected.value) return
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
  async function switchObservation(id: string, guard = () => true) {
    const request = ++contextRequest
    if (!guard()) return false
    if (id === observationId.value) return true
    const generation = lifecycle
    const current = () => request === contextRequest && generation === lifecycle && guard()
    const experiment = observations.value.find((item) => item.id === id)?.parent_id
    if (!experiment) throw new Error(t('classicTargetUnavailable'))
    const [plotResult, fieldResult, datasetResult, draftResult] = await Promise.all([
      api().GET('/api/v1/plots', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/fields', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/datasets', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: id } },
      }),
    ])
    if (!current()) return false
    const saved = collectionOnly(unwrap(plotResult))
    const nextFields = unwrap(fieldResult)
    const nextDatasets = sortLayers(unwrap(datasetResult))
    const draft = unwrap(draftResult)
    let restore = false
    if (draft && JSON.stringify(draft.features) !== JSON.stringify(saved.features)) {
      try {
        await confirmAction(t('draftFound'), t('draft'), {
          confirmButtonText: t('restoreDraft'),
          cancelButtonText: t('discard'),
        })
        restore = true
      } catch {
        // Declining the restore leaves the destination draft available on a later visit.
      }
    }
    if (!(await allowLeave(current)) || !current()) return false
    resetObservationState()
    const committed = lifecycle
    observationId.value = id
    experimentId.value = experiment
    fields.value = nextFields
    fieldId.value = nextFields[0]?.id || ''
    datasets.value = nextDatasets
    collection.value = restore && draft ? collectionOnly(draft) : saved
    dirty.value = restore
    resetHistory()
    datasetId.value =
      stats.value[id]?.thumbnail_dataset_id ||
      datasets.value.find((item) => item.data.kind === 'raster')?.id ||
      ''
    void perform(persistView)
    return guard() && committed === lifecycle
  }
  async function openObservation(id: string) {
    if (await switchObservation(id)) openDocument.value('map')
  }
  async function selectExperiment(id: string, guard = () => true, show = true) {
    const request = ++contextRequest
    const generation = lifecycle
    const current = () => request === contextRequest && generation === lifecycle && guard()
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
  async function newWorkspace(body: components['schemas']['WorkspaceCreate']) {
    if (!(await allowLeave())) return
    const result = unwrap(await api().POST('/api/v1/workspace/create', { body }))
    resetProject()
    workspace.value = result
    await refresh()
    rememberRecent(body.path)
  }
  async function openWorkspacePath(path: string) {
    const result = unwrap(
      await api().POST('/api/v1/workspace/open', { body: { path, mode: 'selected' } }),
    )
    resetProject()
    workspace.value = result
    rememberRecent(path)
    await restoreWorkspace()
  }
  async function openWorkspace() {
    if (!(await allowLeave())) return
    const paths = await window.yzpt.dialogs.open('directory')
    if (paths[0]) await openWorkspacePath(paths[0])
  }
  async function openRecentWorkspace(path: string) {
    if (!(await allowLeave())) return
    await openWorkspacePath(await window.yzpt.dialogs.recent(path))
  }
  async function closeWorkspace() {
    if (!(await allowLeave())) return
    unwrap(await api().POST('/api/v1/workspace/close'))
    resetProject()
    workspace.value = { path: null, project: null }
    experiments.value = []
    observations.value = []
    datasets.value = []
    stats.value = {}
    jobs.value = []
  }
  async function transitionWorkspace(
    action: () => Promise<components['schemas']['WorkspaceView']>,
  ): Promise<boolean> {
    if (!(await allowLeave())) return false
    const result = await action()
    resetProject()
    workspace.value = result
    experiments.value = []
    observations.value = []
    datasets.value = []
    stats.value = {}
    jobs.value = []
    if (result.path) await restoreWorkspace()
    recent.value = unwrap(await api().GET('/api/v1/settings')).recent || []
    await subscribeJobs()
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
    const next = normalizeAppearance({
      ...normalizeAppearance(preferences.value.appearance ?? cachedAppearance()),
      ...patch,
    })
    await savePreferences({ appearance: next })
  }
  function togglePanel(name: 'explorer' | 'inspector') {
    panels[name] = !panels[name]
    persistPanels()
  }
  function dispose() {
    jobSubscriptionGeneration++
    streamController?.abort()
    clearTimeout(draftTimer)
  }
  return {
    workspace,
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
    panels,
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
