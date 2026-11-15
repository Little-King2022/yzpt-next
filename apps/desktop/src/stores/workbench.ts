// SPDX-License-Identifier: AGPL-3.0-only
import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, connect, eventStream, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { History } from '../app/history'
import { t } from '../app/i18n'

export type RecordView = components['schemas']['Record']
export type Collection = components['schemas']['PlotCollection']
export type Job = components['schemas']['JobView']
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

export const useWorkbench = defineStore('workbench', () => {
  const workspace = ref<components['schemas']['WorkspaceView']>({ path: null, project: null })
  const experiments = ref<RecordView[]>([]),
    observations = ref<RecordView[]>([]),
    sensors = ref<RecordView[]>([]),
    datasets = ref<RecordView[]>([]),
    fields = ref<RecordView[]>([])
  const experimentId = ref(''),
    observationId = ref(''),
    fieldId = ref(''),
    datasetId = ref('')
  const jobs = ref<Job[]>([]),
    connected = ref(false),
    gpu = ref('CPU'),
    busy = ref(false)
  const collection = shallowRef<Collection>(emptyCollection()),
    pending = shallowRef<Collection | null>(null)
  const selectedIds = ref<string[]>([]),
    dirty = ref(false),
    historyVersion = ref(0)
  let history = new History(collection.value)
  let draftTimer: ReturnType<typeof setTimeout> | undefined
  let streamController: AbortController | undefined
  let lifecycle = 0
  const theme = ref<'light' | 'dark'>('light'),
    recent = ref<string[]>([])
  const layout = ref<Record<string, unknown> | null>(null)
  const dialog = ref<string | null>(null)
  const mapAction = shallowRef<(name: string, params?: unknown) => void>(() => {})
  const openDocument = shallowRef<(type: string) => void>(() => {})
  const resetLayout = shallowRef<() => void>(() => {})
  const coordinate = ref('—'),
    scale = ref('—'),
    tool = ref('pan'),
    snapping = ref(true)
  const vectorStyle = ref({
    mode: 'single',
    field: 'variety',
    color: '#20866a',
    label: 'plot_code',
  })
  const mapView = ref<Record<string, any>>({})
  const activeDataset = computed(() => datasets.value.find((item) => item.id === datasetId.value))
  const activeObservation = computed(() =>
    observations.value.find((item) => item.id === observationId.value),
  )
  const activeExperiment = computed(() =>
    experiments.value.find((item) => item.id === experimentId.value),
  )
  const running = computed(
    () => jobs.value.filter((job) => ['queued', 'running'].includes(job.state)).length,
  )
  const canUndo = computed(() => {
      void historyVersion.value
      return history.canUndo
    }),
    canRedo = computed(() => {
      void historyVersion.value
      return history.canRedo
    })

  async function perform<T>(action: () => Promise<T>): Promise<T | undefined> {
    try {
      return await action()
    } catch (error) {
      ElMessage.error(error instanceof Error ? error.message : t('error'))
    }
  }
  async function initialize() {
    await connect()
    const health = unwrap(await api().GET('/health'))
    connected.value = true
    gpu.value = String(health.gpu.device)
    const settings = unwrap(await api().GET('/api/v1/settings'))
    theme.value = settings.theme || 'light'
    recent.value = settings.recent || []
    layout.value = settings.layout || null
    workspace.value = unwrap(await api().GET('/api/v1/workspace'))
    if (workspace.value.path) {
      await refresh()
      const state = unwrap(await api().GET('/api/v1/view-state'))
      mapView.value = state.map_view || {}
      if (state.vector_style && Object.keys(state.vector_style).length)
        Object.assign(vectorStyle.value, state.vector_style)
      if (
        state.observation_id &&
        observations.value.some((item) => item.id === state.observation_id)
      )
        await switchObservation(state.observation_id)
      if (datasets.value.some((item) => item.id === state.dataset_id))
        datasetId.value = state.dataset_id || ''
    }
    streamController?.abort()
    streamController = new AbortController()
    void eventStream((event) => {
      const job = event.data as Job
      if (!job.id) return
      const index = jobs.value.findIndex((item) => item.id === job.id)
      const freshFinish = index < 0 || jobs.value[index].state !== job.state
      if (index >= 0) jobs.value[index] = job
      else jobs.value.push(job)
      if (freshFinish && event.event === 'job.finished' && job.state === 'succeeded')
        void perform(async () => {
          if (job.result?.dataset) {
            await refreshData()
            if (job.params.observation_id === observationId.value && job.result.dataset_id)
              datasetId.value = job.result.dataset_id
          }
          if (job.result?.pending && job.params.observation_id === observationId.value)
            pending.value = job.result.pending as Collection
        })
    }, streamController.signal)
  }
  async function refresh() {
    const [exps, obs, profiles] = await Promise.all([
      api().GET('/api/v1/experiments'),
      api().GET('/api/v1/observations'),
      api().GET('/api/v1/sensors'),
    ])
    experiments.value = unwrap(exps)
    observations.value = unwrap(obs)
    sensors.value = unwrap(profiles)
    jobs.value = unwrap(await api().GET('/api/v1/jobs'))
    await refreshData()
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
    datasets.value = result
    datasets.value.sort((a, b) => (b.data.style?.order || 0) - (a.data.style?.order || 0))
  }
  async function allowLeave() {
    if (!dirty.value && !pending.value) return true
    try {
      await ElMessageBox.confirm(t('discardEdits'), t('unsaved'), {
        confirmButtonText: t('discard'),
        cancelButtonText: t('cancel'),
        type: 'warning',
      })
      if (observationId.value) {
        collection.value = collectionOnly(
          unwrap(
            await api().GET('/api/v1/plots', {
              params: { query: { observation_id: observationId.value } },
            }),
          ),
        )
        unwrap(
          await api().PUT('/api/v1/drafts/{observation_id}', {
            params: { path: { observation_id: observationId.value } },
            body: { collection: collection.value },
          }),
        )
        dirty.value = false
        history = new History(collection.value)
        historyVersion.value++
      }
      pending.value = null
      return true
    } catch {
      return false
    }
  }
  function resetProject() {
    lifecycle++
    clearTimeout(draftTimer)
    observationId.value = ''
    experimentId.value = ''
    fieldId.value = ''
    datasetId.value = ''
    fields.value = []
    datasets.value = []
    mapView.value = {}
    pending.value = null
    selectedIds.value = []
    dirty.value = false
    collection.value = emptyCollection()
    history = new History(collection.value)
    historyVersion.value++
  }
  async function switchObservation(id: string) {
    if (id === observationId.value || !(await allowLeave())) return
    lifecycle++
    clearTimeout(draftTimer)
    const generation = lifecycle
    observationId.value = id
    experimentId.value = observations.value.find((item) => item.id === id)?.parent_id || ''
    pending.value = null
    selectedIds.value = []
    dirty.value = false
    datasetId.value = ''
    datasets.value = []
    fields.value = []
    fieldId.value = ''
    collection.value = emptyCollection()
    history = new History(collection.value)
    historyVersion.value++
    mapView.value = {}
    const [plotResult, fieldResult] = await Promise.all([
      api().GET('/api/v1/plots', { params: { query: { observation_id: id } } }),
      api().GET('/api/v1/fields', { params: { query: { observation_id: id } } }),
    ])
    if (generation !== lifecycle) return
    collection.value = collectionOnly(unwrap(plotResult))
    fields.value = unwrap(fieldResult)
    fieldId.value = fields.value[0]?.id || ''
    const draft = unwrap(
      await api().GET('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: id } },
      }),
    )
    if (draft && JSON.stringify(draft.features) !== JSON.stringify(collection.value.features)) {
      try {
        await ElMessageBox.confirm(t('draftFound'), t('draft'), {
          confirmButtonText: t('restoreDraft'),
          cancelButtonText: t('discard'),
        })
        collection.value = collectionOnly(draft)
        dirty.value = true
      } catch {
        unwrap(
          await api().PUT('/api/v1/drafts/{observation_id}', {
            params: { path: { observation_id: id } },
            body: { collection: collection.value },
          }),
        )
      }
    }
    history = new History(collection.value)
    historyVersion.value++
    await refreshData()
    datasetId.value = datasets.value.find((item) => item.data.kind === 'raster')?.id || ''
    await persistView()
  }
  async function selectExperiment(id: string) {
    if (experimentId.value === id && !observationId.value) return
    if (!(await allowLeave())) return
    resetProject()
    experimentId.value = id
    datasets.value = []
    mapView.value = {}
    await persistView()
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
  async function newWorkspace(body: components['schemas']['WorkspaceCreate']) {
    if (!(await allowLeave())) return
    const result = unwrap(await api().POST('/api/v1/workspace/create', { body }))
    resetProject()
    workspace.value = result
    await refresh()
    recent.value = [body.path, ...recent.value.filter((path) => path !== body.path)].slice(0, 10)
  }
  async function openWorkspace() {
    if (!(await allowLeave())) return
    const paths = await window.yzpt.dialogs.open('directory')
    if (!paths[0]) return
    const result = unwrap(await api().POST('/api/v1/workspace/open', { body: { path: paths[0] } }))
    resetProject()
    workspace.value = result
    await refresh()
  }
  async function closeWorkspace() {
    if (!(await allowLeave())) return
    unwrap(await api().POST('/api/v1/workspace/close'))
    resetProject()
    workspace.value = { path: null, project: null }
    experiments.value = []
    observations.value = []
    datasets.value = []
    jobs.value = []
  }
  async function openRecentWorkspace(path: string) {
    if (!(await allowLeave())) return
    const granted = await window.yzpt.dialogs.recent(path)
    const result = unwrap(await api().POST('/api/v1/workspace/open', { body: { path: granted } }))
    resetProject()
    workspace.value = result
    await refresh()
  }
  function edited(next: Collection) {
    collection.value = history.push(structuredClone(collectionOnly(next)))
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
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
    collection.value = history.undo()
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
  }
  function redo() {
    collection.value = history.redo()
    historyVersion.value++
    dirty.value = true
    scheduleDraft()
  }
  async function savePlots(ignoreOverlaps = false) {
    await ensureField()
    const result = await api().POST('/api/v1/plots:batch', {
      body: {
        ...collectionOnly(collection.value),
        observation_id: observationId.value,
        field_id: fieldId.value,
        ignore_overlaps: ignoreOverlaps,
      },
    })
    if (result.error) {
      const error = result.error as Partial<components['schemas']['Problem']>
      if (error.code === 'overlapping_plots') {
        try {
          await ElMessageBox.confirm(t('overlapConfirm'), t('confirm'), {
            type: 'warning',
            confirmButtonText: t('save'),
            cancelButtonText: t('cancel'),
          })
          return savePlots(true)
        } catch {
          return
        }
      }
    }
    collection.value = collectionOnly(unwrap(result))
    history = new History(collection.value)
    historyVersion.value++
    dirty.value = false
    selectedIds.value = []
    clearTimeout(draftTimer)
    unwrap(
      await api().PUT('/api/v1/drafts/{observation_id}', {
        params: { path: { observation_id: observationId.value } },
        body: { collection: collection.value },
      }),
    )
    ElMessage.success(t('saveSuccess'))
  }
  async function importData(kind: 'raster' | 'table' | 'pointcloud') {
    const paths = await window.yzpt.dialogs.open(kind, true)
    for (const path of paths)
      unwrap(
        await api().POST('/api/v1/datasets:import', {
          body: { path, kind, observation_id: observationId.value },
        }),
      )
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
  async function toggleTheme() {
    theme.value = theme.value === 'light' ? 'dark' : 'light'
    await window.yzpt.app.theme(theme.value)
    unwrap(await api().PUT('/api/v1/settings', { body: { theme: theme.value } }))
  }
  function dispose() {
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
    experimentId,
    observationId,
    fieldId,
    datasetId,
    jobs,
    connected,
    gpu,
    busy,
    collection,
    pending,
    selectedIds,
    dirty,
    theme,
    recent,
    layout,
    dialog,
    tool,
    snapping,
    vectorStyle,
    mapAction,
    openDocument,
    resetLayout,
    coordinate,
    scale,
    activeDataset,
    activeObservation,
    activeExperiment,
    running,
    canUndo,
    canRedo,
    perform,
    initialize,
    refresh,
    refreshData,
    switchObservation,
    selectExperiment,
    ensureField,
    newWorkspace,
    openWorkspace,
    closeWorkspace,
    edited,
    undo,
    redo,
    savePlots,
    importData,
    importPlots,
    toggleTheme,
    dispose,
    allowLeave,
    mapView,
    persistView,
    openRecentWorkspace,
  }
})
